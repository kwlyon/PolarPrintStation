"""Optional offscreen smoke test. It contacts simulated printers only."""
from dataclasses import replace
from importlib.util import find_spec
import os
from pathlib import Path
from ipaddress import IPv4Network
from tempfile import TemporaryDirectory
from time import monotonic
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@unittest.skipUnless(find_spec("PyQt5"), "PyQt5 is required for the offscreen GUI test")
class GuiTest(unittest.TestCase):
    def test_dashboard_detail_and_queue_in_demo(self):
        from PyQt5.QtCore import QLockFile
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QApplication
        from polarprintstation.app import Window
        from polarprintstation.mesh import Mesh, write_stl

        application = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as directory:
            path = Path(directory)
            lock = QLockFile(str(path / "test.lock"))
            self.assertTrue(lock.tryLock(0))
            window = Window(path, IPv4Network("192.168.10.0/24"), True, lock)
            try:
                window.show()
                QTest.qWait(650)
                self.assertEqual(len(window.cards), 3)
                self.assertTrue(all(view.simulated for view in window.views.values()))
                self.assertTrue(all(view.state == "Ready" for view in window.views.values()))
                window._open_printer("demo-1")
                self.assertIn("SIMULATED", window.detail.title.text())
                mesh = Mesh((((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 1.0)),))
                model = path / "preview.stl"
                write_stl(model, mesh)
                window._show(1)
                window.prep.load_model(model)
                for _ in range(20):
                    QTest.qWait(100)
                    if not window.activity:
                        break
                window.prep.stage_model()
                for _ in range(20):
                    QTest.qWait(100)
                    if not window.activity:
                        break
                window._render()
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
