"""Optional offscreen smoke test. It contacts simulated printers only."""
from dataclasses import replace
from importlib.util import find_spec
import os
from pathlib import Path
from ipaddress import IPv4Network
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@unittest.skipUnless(find_spec("PyQt5"), "PyQt5 is required for the offscreen GUI test")
class GuiTest(unittest.TestCase):
    def test_commission_new_simulator_from_manage_printers_and_edit_it(self):
        from PyQt5.QtCore import QLockFile, Qt
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QApplication, QDialog, QMessageBox, QPushButton, QTableWidget
        from polarprintstation.app import Window
        from polarprintstation.commission_dialog import CommissionDialog
        from polarprintstation.widgets import PrinterEditor

        application = QApplication.instance() or QApplication([])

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
                    self.assertEqual(dialog.available.keys(), dialog.profile_boxes.keys())
                    dialog.profile_boxes["200 Center"].setChecked(True)
                    if updating:
                        self.assertTrue(dialog.control_boxes["z_up"].isChecked())
                        dialog.control_boxes["z_up"].setChecked(False)
                        dialog.control_boxes["home"].setChecked(True)
                        dialog.diameter.setValue(185)
                    else:
                        self.assertEqual(dialog.diameter.value(), 190)
                        self.assertEqual(dialog.height.value(), 140)
                        self.assertFalse(dialog.control_boxes["home"].isChecked())
                        dialog.control_boxes["z_up"].setChecked(True)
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
                window._toggle_mode()
                with patch.object(QDialog, "exec_", modal), patch.object(QMessageBox, "warning",
                        side_effect=lambda *args: self.fail(str(args[-1]))):
                    window._manage()
                    updating = True
                    window._manage()
                self.assertEqual(seen[0], seen[1])
                view = window.views[seen[0]]
                self.assertEqual(view.commissioning.diameter, 185)
                self.assertTrue(view.commissioning.allows("home"))
                self.assertFalse(view.commissioning.allows("z_up"))
                worker = window.workers[seen[0]]
                worker.submit("scenario", "Disconnect").result(1)
                wait_until(lambda: not window.views[seen[0]].online)
                worker.submit("scenario", "Normal").result(1)
                wait_until(lambda: window.views[seen[0]].state == "Ready")
                self.assertEqual(window.views[seen[0]].commissioning, view.commissioning)
                self.assertTrue((path / "commissioned.json").is_file())
            finally:
                window.close()
                lock.unlock()
                application.processEvents()

    def test_dashboard_detail_and_queue_in_demo(self):
        from PyQt5.QtCore import QLockFile
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QApplication
        from polarprintstation.app import Window
        from polarprintstation.mesh import Mesh, write_stl

        application = QApplication.instance() or QApplication([])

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
                for key, view in window.views.items():
                    window.views[key] = replace(view, print_disabled=True, files_at=monotonic() - 60)
                window._queue_control_states()
                self.assertFalse(start.isEnabled())
                self.assertTrue(window.start_reasons.isVisible())
                text = window.start_reasons.toPlainText()
                self.assertIn("Demo 01", text)
                self.assertIn("Native firmware has disabled print start", text)
                self.assertIn("Printer file list is stale", text)
            finally:
                window.close()
                lock.unlock()
                application.processEvents()
