"""Optional offscreen smoke test. It contacts simulated printers only."""
from dataclasses import replace
from importlib.util import find_spec
import os
from pathlib import Path
from ipaddress import IPv4Network
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch

from qt_test_support import dispose_widget, gui_application

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@unittest.skipUnless(find_spec("PyQt5"), "PyQt5 is required for the offscreen GUI test")
class GuiTest(unittest.TestCase):
    def enter_maintenance(self, window):
        from PyQt5.QtWidgets import QInputDialog

        with patch.object(QInputDialog, "getText", return_value=("operator passphrase", True)):
            window.mode.click()
        self.assertTrue(window.maintenance)

    def test_window_shutdown_discards_queued_and_late_worker_signals(self):
        from concurrent.futures import Future, ThreadPoolExecutor
        from threading import get_ident
        from unittest.mock import Mock

        from PyQt5.QtCore import Qt
        from polarprintstation.app import Window

        application = gui_application()
        with TemporaryDirectory() as directory:
            window = Window(Path(directory), IPv4Network("192.168.10.0/24"), True, None)
            try:
                window.show()
                window.dashboard_reflow.start(0)
                callback = Mock()
                window._relay_future(Future(), callback)
                self.assertTrue(window.close())
                self.assertFalse(window.dashboard_reflow.isActive())
                application.processEvents()
                callback.assert_not_called()

                emitted = Mock()
                bridge = window.bridge
                bridge.future.connect(emitted, Qt.DirectConnection)
                destroyed_on = []
                owner = get_ident()
                window.destroyed.connect(lambda: destroyed_on.append(get_ident()))
                with ThreadPoolExecutor(max_workers=1) as worker:
                    worker.submit(window._relay_future, Future(), callback).result(timeout=3)
                    emitted.assert_not_called()
                    dispose_widget(window)
                    self.assertEqual(destroyed_on, [owner])
                    worker.submit(bridge.send, "future", Future(), callback).result(timeout=3)
                    emitted.assert_not_called()
                for thread in window.retired:
                    thread.join(timeout=3)
                    self.assertFalse(thread.is_alive(), thread.name)
            finally:
                dispose_widget(window)

    def test_maintenance_password_setup_change_and_master_login(self):
        from PyQt5.QtCore import QLockFile
        from PyQt5.QtWidgets import QInputDialog, QLineEdit, QMessageBox
        from polarprintstation.app import Window
        from polarprintstation.maintenance_password import PASSWORD_FLAG
        from polarprintstation.storage import Store

        gui_application()
        with TemporaryDirectory() as directory:
            path = Path(directory)
            lock = QLockFile(str(path / "test.lock"))
            self.assertTrue(lock.tryLock(0))
            window = Window(path, IPv4Network("192.168.10.0/24"), False, lock)
            window.show()
            try:
                with (patch.object(QInputDialog, "getText", side_effect=[("first", True), ("typo", True)]) as prompt,
                      patch.object(QMessageBox, "warning") as warning):
                    window.mode.click()
                    self.assertFalse(window.maintenance)
                    self.assertTrue(window.change_password.isHidden())
                    self.assertIsNone(window.store.get_flag(PASSWORD_FLAG))
                    warning.assert_called_once()
                    self.assertTrue(all(call.args[-1] == QLineEdit.Password for call in prompt.call_args_list))
                self.enter_maintenance(window)
                self.assertTrue(window.change_password.isVisible())
                original = window.store.get_flag(PASSWORD_FLAG)
                self.assertNotIn("operator passphrase", original)
                window.mode.click()
                with (patch.object(QInputDialog, "getText", return_value=("bad password", True)),
                      patch.object(QMessageBox, "warning") as warning):
                    window.mode.click()
                    window._change_password()
                    warning.assert_called_once()
                    self.assertFalse(window.maintenance)
                    self.assertEqual(window.store.get_flag(PASSWORD_FLAG), original)
                with patch.object(QInputDialog, "getText", return_value=("Polar3D1064", True)):
                    window.mode.click()
                self.assertTrue(window.maintenance)
                self.assertEqual(window.store.get_flag(PASSWORD_FLAG), original)
                with patch.object(QInputDialog, "getText", return_value=("new password", True)):
                    window.change_password.click()
                window.mode.click()
                with (patch.object(QInputDialog, "getText", return_value=("operator passphrase", True)),
                      patch.object(QMessageBox, "warning")):
                    window.mode.click()
                self.assertFalse(window.maintenance)
                with patch.object(QInputDialog, "getText", return_value=("new password", True)):
                    window.mode.click()
                self.assertTrue(window.maintenance)
                self.assertNotEqual(window.store.get_flag(PASSWORD_FLAG), original)
            finally:
                dispose_widget(window)
                lock.unlock()
            stored = Store(path / "station.sqlite3")
            try:
                self.assertNotIn("new password", stored.get_flag(PASSWORD_FLAG))
            finally:
                stored.close()

    def test_native_web_controls_only_open_in_live_maintenance(self):
        from PyQt5.QtCore import QLockFile
        from PyQt5.QtWidgets import QMessageBox
        from polarprintstation.app import Window
        from polarprintstation.printers import Printer, Snapshot

        gui_application()
        with TemporaryDirectory() as directory:
            path = Path(directory)
            lock = QLockFile(str(path / "test.lock"))
            self.assertTrue(lock.tryLock(0))
            window = Window(path, IPv4Network("192.168.10.0/24"), False, lock)
            window.show()
            printer = Printer("polar4", "Polar4", "192.168.10.104")
            window.views[printer.id] = Snapshot(printer)
            try:
                window._open_printer(printer.id)
                control = window.detail.controls["web_control"]
                with patch("polarprintstation.app.QDesktopServices.openUrl", return_value=True) as open_url:
                    self.assertTrue(control.isHidden())
                    window._detail_request("web_control")
                    open_url.assert_not_called()
                    self.enter_maintenance(window)
                    self.assertNotIn("maintenance", window.detail.controls)
                    self.assertTrue(window.detail.controls["filament"].isVisible())
                    with patch.object(window, "notice") as notice:
                        window.issue(printer.id, "home", maintenance=True)
                        notice.assert_called_once_with("This operation is unavailable in the station.")
                    self.assertTrue(control.isVisible())
                    control.click()
                    open_url.assert_called_once()
                    self.assertEqual(open_url.call_args.args[0].toString(), "http://192.168.10.104/")
                    open_url.reset_mock()
                    window.views[printer.id] = Snapshot(replace(printer, address="192.168.1.104"))
                    control.click()
                    open_url.assert_not_called()
                    window.demo = True
                    window._render_detail()
                    self.assertTrue(control.isHidden())
                    window._detail_request("web_control")
                    open_url.assert_not_called()
            finally:
                dispose_widget(window)
                lock.unlock()

    def test_queue_permanent_deletion_is_maintenance_only_and_refreshes_rows(self):
        from PyQt5.QtCore import QItemSelectionModel, QLockFile
        from PyQt5.QtWidgets import QInputDialog, QMessageBox
        from polarprintstation.app import Window

        gui_application()
        with TemporaryDirectory() as directory:
            path = Path(directory)
            lock = QLockFile(str(path / "test.lock"))
            self.assertTrue(lock.tryLock(0))
            window = Window(path, IPv4Network("192.168.10.0/24"), True, lock)
            window.show()
            try:
                model = path / "part.stl"
                model.write_bytes(b"source model")
                queued = window.store.add_job(model.name, model, "", "200 Center")
                completed = window.store.add_job("completed.stl", None, "demo-1", "200 Center")
                canceled = window.store.add_job("canceled.stl", None, "demo-1", "200 Center")
                unresolved = window.store.add_job("unresolved.stl", None, "demo-1", "200 Center")
                window.store.transition(completed.id, "Queued", "Completed")
                window.store.transition(canceled.id, "Queued", "Canceled")
                window.store.reserve(unresolved.id, "demo-1")
                window.store.transition(unresolved.id, "Starting", "Needs review")
                window._show(2)
                window._render()
                self.assertTrue(window.delete_selected.isHidden())
                self.assertTrue(window.delete_finished.isHidden())
                window._delete_queue_jobs(finished=True)
                self.assertEqual(len(window.store.jobs()), 4)
                self.enter_maintenance(window)
                selection = window.table.selectionModel()
                for row in (0, 1):
                    selection.select(window.table.model().index(row, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
                self.assertEqual(len(window._selected_job_ids()), 2)
                window._jobs_changed()
                window._render()
                self.assertEqual(set(window._selected_job_ids()), {queued.id, completed.id})
                self.assertTrue(window.delete_selected.isEnabled())
                with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as approval:
                    window.delete_selected.click()
                    self.assertIn("delete 2 job", approval.call_args.args[2])
                    self.assertEqual(window.table.rowCount(), 2)
                    window.delete_finished.click()
                    self.assertIn("delete 1 job", approval.call_args.args[2])
                self.assertEqual(window.table.rowCount(), 1)
                self.assertEqual(window.store.occupied("demo-1").id, unresolved.id)
                self.assertEqual(model.read_bytes(), b"source model")
                window.table.selectRow(0)
                self.assertTrue(window.delete_selected.isEnabled())
                self.assertTrue(window.queue_buttons["Reconcile"].isEnabled())
                window.views["demo-1"] = replace(window.views["demo-1"], online=False)
                with (patch.object(QInputDialog, "getItem", return_value=("Failed", True)),
                      patch.object(window.dispatch, "issue") as issue):
                    window.queue_buttons["Reconcile"].click()
                    self.assertEqual(window.store.job(unresolved.id).state, "Failed")
                    issue.assert_not_called()
                with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                    window.table.selectRow(0)
                    window.delete_selected.click()
                self.assertEqual(window.table.rowCount(), 0)
                window._toggle_mode()
                self.assertTrue(window.delete_selected.isHidden())
                self.assertTrue(window.delete_finished.isHidden())
            finally:
                dispose_widget(window)
                lock.unlock()

    def test_legacy_commissioning_keeps_draft_across_status_reconnect(self):
        from dataclasses import replace
        from PyQt5.QtWidgets import QDialog
        from polarprintstation.commission_dialog import CommissionDialog
        from polarprintstation.commissioning import verified_commissioning
        from polarprintstation.printers import Printer, Snapshot
        from polarprintstation.protocol import Telemetry

        gui_application()
        printer = Printer("legacy", "Polar4", "192.168.10.104", "P3D01032")
        status = Telemetry.parse({"status": 0, "progress": "", "stl": None})
        original = Snapshot(printer, online=True, serial=printer.serial, firmware="1.4.01",
                            telemetry=status, status_at=monotonic() - 45, print_disabled=False,
                            session=object())
        views = [original]
        approved = []
        checks = []
        def save(identity, available, draft, checked):
            approved.append(verified_commissioning(views[0], identity, available, None, draft, checked))
        dialog = CommissionDialog(None, lambda: views[0], lambda _: None,
                                  lambda receive: receive({"200 Center": "layer_height = 0.2"}, {}),
                                  save, lambda: None, refresh_status=lambda: checks.append("reconnect"),
                                  refresh_blocker=lambda: views[0].status_refresh_blocker())
        dialog.show()
        try:
            self.assertTrue(dialog.status_refresh.isEnabled())
            self.assertFalse(dialog.save_button.isEnabled())
            self.assertNotIn("wizard", dialog.control_boxes)
            self.assertNotIn("camera", dialog.control_boxes)
            self.assertNotIn("heater_limit", dialog.checks)
            dialog.profile_boxes["200 Center"].setChecked(True)
            dialog.diameter.setValue(185)
            dialog.checks["dimensions"].setChecked(True)
            dialog.checks["native_print"].setChecked(True)
            dialog.status_refresh.click()
            self.assertEqual(checks, ["reconnect"])
            views[0] = replace(original, online=False)
            dialog.refresh()
            views[0] = replace(original, session=object(), status_at=monotonic(), print_disabled=None)
            dialog.refresh()
            self.assertFalse(dialog.save_button.isEnabled())
            views[0] = replace(views[0], print_disabled=False)
            dialog.refresh()
            self.assertTrue(dialog.save_button.isEnabled())
            self.assertTrue(dialog.checks["native_print"].isChecked())
            self.assertEqual(dialog.diameter.value(), 185)
            dialog.checks["idle"].setChecked(True)
            dialog.save_button.click()
            self.assertEqual(dialog.result(), QDialog.Accepted)
            self.assertEqual(approved[0]["ready"], [0, ""])
            self.assertEqual(approved[0]["controls"], [])
            self.assertIsNone(approved[0]["max_temperature_c"])
        finally:
            dispose_widget(dialog)

    def test_update_helper_requires_printer_confirmation_and_restarts(self):
        from PyQt5.QtCore import QProcess
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QMessageBox
        from polarprintstation.update_helper import UpdateWindow
        from polarprintstation.updates import GUI_PROMPT, UpdateContext

        gui_application()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = root / "updater.py"
            fixture.write_text(
                "import json\n"
                f"prefix = {GUI_PROMPT!r}\n"
                "print(prefix + json.dumps(dict(prompt='Install approved commit?', token='UPDATE')), flush=True)\n"
                "assert input() == 'UPDATE'\n"
                "print(prefix + json.dumps(dict(prompt='Check the printers', token='PRINTERS IDLE')), flush=True)\n"
                "if input() != 'PRINTERS IDLE':\n"
                "    print('Operator canceled', flush=True)\n"
                "    raise SystemExit(1)\n"
                "print('Simulated update installed', flush=True)\n",
                encoding="utf-8",
            )
            context = UpdateContext(root, Path(sys.executable), root, "192.168.10.0/24", demo=True)
            for choice, outcome in ((QMessageBox.Yes, "Simulated update installed"),
                                    (QMessageBox.Cancel, "Operator canceled")):
                with (self.subTest(choice=choice),
                    patch.object(UpdateContext, "install_command", return_value=[sys.executable, "-u", str(fixture)]),
                    patch.object(QMessageBox, "exec_", return_value=choice) as prompt,
                    patch("polarprintstation.update_helper.subprocess.Popen") as restart,
                ):
                    window = UpdateWindow(context, "b" * 40, 2147483647)
                    with patch.object(Path, "read_bytes", return_value=b"polarprintstation\0"):
                        window._wait_for_exit()
                    self.assertEqual(window.process.state(), QProcess.NotRunning)
                    window.show()
                    deadline = monotonic() + 5
                    while window.busy and monotonic() < deadline:
                        QTest.qWait(20)
                    self.assertFalse(window.busy, window.output.toPlainText())
                    prompt.assert_called_once()
                    restart.assert_called_once()
                    self.assertEqual(restart.call_args.args[0], context.restart_command())
                    self.assertIn(outcome, (root / "update.log").read_text(encoding="utf-8"))
                    if choice == QMessageBox.Cancel:
                        self.assertTrue(window.isVisible())
                    dispose_widget(window)

    def test_update_button_keeps_station_open_until_an_idle_operator_approves(self):
        from PyQt5.QtCore import QLockFile
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QMessageBox
        from polarprintstation.app import Window
        from polarprintstation.updates import UpdateCandidate, UpdateContext

        gui_application()
        with TemporaryDirectory() as directory:
            path = Path(directory)
            lock = QLockFile(str(path / "test.lock"))
            self.assertTrue(lock.tryLock(0))
            context = UpdateContext(path, Path(sys.executable), path, "192.168.10.0/24", demo=True)
            candidate = UpdateCandidate("b" * 40, "0.3.0")
            window = Window(path, IPv4Network(context.network), True, lock, updates=context)
            window.show()
            try:
                self.assertFalse(window.update_check.isVisible())
                self.enter_maintenance(window)
                self.assertTrue(window.update_check.isVisible())
                pending = window.store.add_job("part.stl", path / "part.stl", "", "200 Center")
                window.store.reserve(pending.id, "demo-1")
                with (patch.object(QMessageBox, "warning") as warning,
                      patch.object(UpdateContext, "handoff") as handoff):
                    window._begin_update(candidate)
                    self.assertIn("Finish active prints", warning.call_args.args[-1])
                    handoff.assert_not_called()
                    self.assertFalse(window.closing)
                window.store.transition(pending.id, "Uploading", "Failed")

                def approve(dialog):
                    self.assertIn("Available 0.3.0 (bbbbbbb)", dialog.text())
                    update = next(btn for btn in dialog.buttons() if btn.text() == "Update && Restart")
                    self.assertTrue(update.isEnabled())
                    update.click()
                    return QMessageBox.AcceptRole

                with (patch("polarprintstation.app.build_info", return_value=("0.2.1", "a" * 40)),
                      patch("polarprintstation.app.check_update", return_value=candidate) as check,
                      patch.object(QMessageBox, "exec_", approve),
                      patch.object(UpdateContext, "handoff") as handoff):
                    window.update_check.click()
                    deadline = monotonic() + 5
                    while not window.closing and monotonic() < deadline:
                        QTest.qWait(20)
                    self.assertTrue(window.closing, window.last_notice)
                    check.assert_called_once_with(path, "a" * 40)
                    handoff.assert_called_once_with(candidate)
            finally:
                dispose_widget(window)
                lock.unlock()

    def test_commission_new_simulator_from_manage_printers_and_edit_it(self):
        from PyQt5.QtCore import QLockFile, Qt
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QDialog, QMessageBox, QPushButton, QTableWidget
        from polarprintstation.app import Window
        from polarprintstation.commission_dialog import CommissionDialog
        from polarprintstation.widgets import PrinterEditor

        gui_application()

        def wait_until(predicate):
            for _ in range(40):
                if predicate():
                    return
                QTest.qWait(100)
            self.fail("The simulator did not reach the expected GUI state.")

        with TemporaryDirectory() as directory, patch("polarprintstation.printers.ConnectionRetry", 0.1):
            path = Path(directory)
            lock = QLockFile(str(path / "test.lock"))
            self.assertTrue(lock.tryLock(0))
            window = Window(path, IPv4Network("192.168.10.0/24"), True, lock)
            seen = []
            updating = False

            def modal(dialog):
                if isinstance(dialog, PrinterEditor):
                    dialog.name.setText("New simulated Polar")
                    dialog.address.setText("192.168.10.20")
                    return QDialog.Accepted
                if isinstance(dialog, CommissionDialog):
                    dialog.show()
                    wait_until(lambda: dialog.save_button.isEnabled())
                    self.assertIn("MAC 02:", dialog.identity_text.text())
                    from polarprintstation.protocol import NATIVE_PROFILES, SUPPORT_PROFILES
                    self.assertEqual(set(dialog.available), set(NATIVE_PROFILES))
                    self.assertTrue(all(dialog.profile_boxes[name].isHidden() for name in SUPPORT_PROFILES))
                    dialog.profile_boxes["200 Center"].setChecked(True)
                    if updating:
                        self.assertTrue(dialog.control_boxes["filament"].isChecked())
                        dialog.control_boxes["filament"].setChecked(False)
                        dialog.control_boxes["stop"].setChecked(True)
                        dialog.diameter.setValue(185)
                    else:
                        self.assertEqual(dialog.diameter.value(), 190)
                        self.assertEqual(dialog.height.value(), 140)
                        self.assertFalse(dialog.control_boxes["stop"].isChecked())
                        dialog.control_boxes["filament"].setChecked(True)
                    for key in ("idle", "dimensions", "native_print", "controls"):
                        dialog.checks[key].setChecked(True)
                    dialog.save_button.click()
                    self.assertEqual(dialog.result(), QDialog.Accepted)
                    return QDialog.Accepted
                if dialog.windowTitle() != "Manage printers":
                    self.fail(f"Unexpected dialog {dialog.windowTitle()}")
                table = dialog.findChild(QTableWidget)
                controls = {control.text(): control for control in dialog.findChildren(QPushButton)}
                if not updating:
                    controls["Add printer"].click()
                row = next(i for i in range(table.rowCount()) if table.item(i, 0).text() == "New simulated Polar")
                table.setCurrentCell(row, 0)
                key = table.item(row, 0).data(Qt.UserRole)
                wait_until(lambda: bool(window.views[key].serial))
                if not updating:
                    wait_until(lambda: table.item(row, 5).text() == "Not commissioned")
                controls["Commission Printer"].click()
                wait_until(lambda: table.item(row, 5).text().startswith("Commissioned"))
                seen.append(key)
                return QDialog.Accepted

            try:
                window.show()
                self.enter_maintenance(window)
                with patch.object(QDialog, "exec_", modal), patch.object(QMessageBox, "warning",
                        side_effect=lambda *args: self.fail(str(args[-1]))):
                    window._manage()
                    updating = True
                    window._manage()
                self.assertEqual(seen[0], seen[1])
                view = window.views[seen[0]]
                self.assertEqual(view.commissioning.diameter, 185)
                self.assertTrue(view.commissioning.allows("stop"))
                self.assertFalse(view.commissioning.allows("filament"))
                worker = window.workers[seen[0]]
                worker.submit("scenario", "Disconnect").result(1)
                wait_until(lambda: not window.views[seen[0]].online)
                worker.submit("scenario", "Normal").result(1)
                wait_until(lambda: window.views[seen[0]].state == "Ready")
                self.assertEqual(window.views[seen[0]].commissioning, view.commissioning)
                self.assertTrue((path / "commissioned.json").is_file())
            finally:
                dispose_widget(window)
                lock.unlock()

    def test_print_anyway_requires_maintenance_and_confirmation(self):
        from PyQt5.QtCore import QLockFile
        from PyQt5.QtWidgets import QMessageBox
        from polarprintstation.app import Window
        from polarprintstation.commissioning import Commissioning
        from polarprintstation.printers import Printer, Snapshot
        from polarprintstation.protocol import Telemetry

        gui_application()
        with TemporaryDirectory() as directory:
            path = Path(directory)
            lock = QLockFile(str(path / "test.lock"))
            self.assertTrue(lock.tryLock(0))
            window = Window(path, IPv4Network("192.168.10.0/24"), False, lock)
            window.show()
            try:
                printer = Printer("polar3", "Polar3", "192.168.10.103", "P3D02413")
                profile = Commissioning.from_record({
                    "serial": printer.serial, "firmware": "17.10.11", "ready": [0, ""], "profiles": ["320 Radius"],
                })
                view = Snapshot(printer, online=True, serial=printer.serial, firmware=profile.firmware,
                                session=object(), commissioning=profile, print_disabled=False, print_reenabled=True,
                                telemetry=Telemetry.parse({"status": 0, "progress": "Idle", "file": None}),
                                status_at=monotonic(), files_at=monotonic(), files=("test.stl",))
                window.store.save_printer(printer, window.network)
                window.views[printer.id] = view
                job = window.store.add_job("test.stl", None, printer.id, "320 Radius")
                window._show(2)
                window._render()
                window.table.selectRow(0)
                self.assertTrue(window.force_start.isHidden())
                window._start_job(force=True)
                self.assertEqual(window.dispatch.candidates(job), [printer.id])
                with (patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as confirm,
                      patch.object(window.dispatch, "begin") as begin):
                    window.queue_buttons["Confirm plate & start"].click()
                    self.assertEqual(confirm.call_args.args[1], "Confirm clear build plate")
                    self.assertIsNone(begin.call_args.kwargs["override"])
                self.enter_maintenance(window)
                self.assertFalse(window.force_start.isEnabled())
                window.views[printer.id] = replace(
                    view, telemetry=Telemetry.parse({"status": 0, "progress": "Standby", "file": None}))
                window._queue_control_states()
                self.assertTrue(window.force_start.isEnabled())
                with (patch.object(QMessageBox, "question", side_effect=[QMessageBox.No, QMessageBox.Yes]) as confirm,
                      patch.object(window.dispatch, "begin") as begin):
                    window.force_start.click()
                    begin.assert_not_called()
                    window.force_start.click()
                    self.assertEqual(confirm.call_args.args[1], "Print Anyway")
                    self.assertIn("Verify at the printer", confirm.call_args.args[2])
                    self.assertEqual(begin.call_args.kwargs["override"][1], (0, "standby"))
                    self.assertTrue(begin.call_args.kwargs["maintenance"])
            finally:
                dispose_widget(window)
                lock.unlock()

    def test_dashboard_detail_and_queue_in_demo(self):
        from PyQt5.QtCore import QLockFile
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QMessageBox
        from polarprintstation.app import Window
        from polarprintstation.mesh import Mesh, write_stl

        gui_application()

        def wait_until(predicate, failure):
            deadline = monotonic() + 4
            while not predicate():
                if monotonic() >= deadline:
                    self.fail(f"{failure}. Last station message: {window.last_notice}")
                QTest.qWait(10)

        with TemporaryDirectory() as directory:
            path = Path(directory)
            lock = QLockFile(str(path / "test.lock"))
            self.assertTrue(lock.tryLock(0))
            window = Window(path, IPv4Network("192.168.10.0/24"), True, lock)
            try:
                window.show()
                self.assertEqual(len(window.cards), 3)
                self.assertTrue(all(view.simulated for view in window.views.values()))
                wait_until(lambda: all(view.state == "Ready" and view.files_at > 0
                                       for view in window.views.values()), "Demo printers did not become ready")
                window._open_printer("demo-1")
                self.assertIn("SIMULATED", window.detail.title.text())
                mesh = Mesh((((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 1.0)),))
                model = path / "preview.stl"
                write_stl(model, mesh)
                # Navigation must populate profiles even if the periodic refresh has not run.
                window.timer.stop()
                window._show(1)
                self.assertIn("200 Center", [window.prep.profile.itemText(i)
                                            for i in range(window.prep.profile.count())])
                window.prep.load_model(model)
                wait_until(lambda: window.prep.model is not None and not window.activity,
                           "Model preview did not finish")
                window.prep.stage_model()
                wait_until(lambda: bool(window.store.jobs()), "Staged model did not reach the queue database")
                self.assertEqual(window.stack.currentIndex(), 2)
                window.timer.start()
                wait_until(lambda: window.table.rowCount() > 0, "Queue view did not render the saved job")
                self.assertEqual(window.table.rowCount(), 1)
                self.assertEqual(window.store.jobs()[0].state, "Queued")
                self.assertFalse(window.store.occupied("demo-1"))
                window.table.setCurrentCell(0, 0)
                start = window.queue_buttons["Confirm plate & start"]
                self.assertTrue(start.isEnabled())
                with (patch.object(QMessageBox, "question", return_value=QMessageBox.No) as confirm,
                      patch.object(window.dispatch, "begin") as dispatch):
                    start.click()
                    wait_until(lambda: confirm.called, "Start did not request a clear-plate confirmation")
                    dispatch.assert_not_called()
                for key, view in window.views.items():
                    window.views[key] = replace(view, print_disabled=True, files_at=monotonic() - 60)
                window._queue_control_states()
                self.assertTrue(start.isEnabled())
                self.assertTrue(window.start_reasons.isVisible())
                text = window.start_reasons.toPlainText()
                self.assertIn("Demo 01", text)
                self.assertIn("Native firmware has disabled print start", text)
                self.assertIn("Printer file list is stale", text)
                with (patch.object(QMessageBox, "information") as explain,
                      patch.object(window.dispatch, "begin") as dispatch):
                    start.click()
                    self.assertIn("Native firmware has disabled print start", explain.call_args.args[-1])
                    window.table.clearSelection()
                    start.click()
                    self.assertEqual(explain.call_args.args[-1], "Select a queued job to start.")
                    dispatch.assert_not_called()
            finally:
                dispose_widget(window)
                lock.unlock()
