"""Offscreen geometry tests for the Pi station's production Qt styles."""

from importlib.util import find_spec
from ipaddress import IPv4Network
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@unittest.skipUnless(find_spec("PyQt5"), "PyQt5 is required for the offscreen GUI test")
class ResponsiveUiTest(unittest.TestCase):
    def setUp(self):
        from PyQt5.QtCore import QLockFile
        from PyQt5.QtGui import QFont, QFontDatabase, QImage
        from PyQt5.QtWidgets import QApplication
        from polarprintstation.app import Window
        from polarprintstation.widgets import STYLE

        self.application = QApplication.instance() or QApplication([])
        self.addCleanup(self.application.setStyleSheet, self.application.styleSheet())
        self.addCleanup(self.application.setFont, self.application.font())
        if os.name == "nt" and not QFontDatabase().families():
            # The Windows offscreen plugin can start without system fonts.
            fonts = Path(os.environ["WINDIR"]) / "Fonts"
            identifiers = [QFontDatabase.addApplicationFont(str(fonts / name))
                           for name in ("segoeui.ttf", "segoeuib.ttf")]
            for identifier in identifiers:
                if identifier >= 0:
                    self.addCleanup(QFontDatabase.removeApplicationFont, identifier)
            self.application.setFont(QFont("Segoe UI"))
        self.application.setStyle("Fusion")
        self.application.setStyleSheet(STYLE)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name)
        lock = QLockFile(str(path / "test.lock"))
        self.assertTrue(lock.tryLock(0))
        self.addCleanup(lock.unlock)
        self.window = Window(path, IPv4Network("192.168.10.0/24"), True, lock, updates=object())
        self.addCleanup(self.close_window)
        self.window.timer.stop()
        self.frame = QImage(640, 480, QImage.Format_RGB32)
        self.frame.fill(0xff698c89)
        camera = patch.object(self.window, "_feed", return_value=(self.frame, "Camera preview"))
        camera.start()
        self.addCleanup(camera.stop)
        self.add_printer(4, "Fourth printer " + "W" * 44)

    def add_printer(self, number, name):
        from polarprintstation.printers import Printer

        window = self.window
        window.store.save_printer(Printer(f"extra-{number}", name, f"192.168.10.{number}",
                                         enabled=False), window.network)
        window._sync_printers(window.store.printers())

    def close_window(self):
        self.window.close()
        self.application.processEvents()

    def settle(self):
        for _ in range(4):
            self.application.processEvents()

    def show_at(self, width, height):
        self.window.resize(width, height)
        self.window.show()
        self.window._render()
        self.settle()
        self.assertEqual((self.window.width(), self.window.height()), (width, height))

    def assert_contained(self, child, parent):
        from PyQt5.QtCore import QPoint, QRect

        bounds = QRect(child.mapTo(parent, QPoint()), child.size())
        self.assertTrue(parent.rect().contains(bounds), (child.objectName(), bounds, parent.rect()))

    def test_four_cards_fit_and_reflow_with_proportional_camera_previews(self):
        window = self.window
        scroll = window.dashboard_scroll
        original_cards = tuple(window.cards.values())
        for size, columns in (((1920, 1080), 3), ((1024, 768), 2), ((1008, 700), 2), ((1366, 768), 3)):
            with self.subTest(size=size):
                self.show_at(*size)
                self.assertEqual(tuple(window.cards.values()), original_cards)
                self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
                for index, card in enumerate(original_cards):
                    self.assertEqual(window.grid.getItemPosition(window.grid.indexOf(card)),
                                     (index // columns, index % columns, 1, 1))
                    self.assert_contained(card, scroll.viewport())
                    self.assert_contained(card.progress, card)
                    self.assertTrue(card.state.text())
                    self.assertIn("Extruder", card.measurements.text())
                    pixmap = card.feed.pixmap()
                    self.assertFalse(pixmap.isNull())
                    self.assertLessEqual(pixmap.width(), card.feed.width())
                    self.assertLessEqual(pixmap.height(), card.feed.height())
                    self.assertAlmostEqual(pixmap.width() / pixmap.height(), 4 / 3, delta=0.02)
                if columns == 2:
                    self.assertEqual(window.cards["extra-4"].title.toolTip(),
                                     window.cards["extra-4"].title.text())
        self.show_at(1920, 1080)
        large_preview = original_cards[0].feed.height()
        self.show_at(860, 600)
        self.assertLess(original_cards[0].feed.height(), large_preview)
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)

    def test_compact_dashboard_keeps_headroom_when_controls_are_taller(self):
        window = self.window
        self.show_at(1008, 700)
        scroll = window.dashboard_scroll
        cards = tuple(window.cards.values())
        grid = window.grid
        margins = grid.contentsMargins()
        viewport_height = scroll.maximumViewportSize().height()
        row_height = (viewport_height - margins.top() - margins.bottom() - grid.spacing()) // 2
        card_chrome = max(card.sizeHint().height() - card.feed.height() for card in cards)
        # Model a desktop theme where the previous 76 px preview floor just overflows.
        extra_height = max(0, row_height - card_chrome - 74)
        for card in cards:
            card.progress.setFixedHeight(card.progress.height() + extra_height)
        self.show_at(1008, 701)
        self.show_at(1008, 700)

        self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
        last_card = cards[-1]
        self.assert_contained(last_card, scroll.viewport())
        self.assertGreaterEqual(viewport_height - last_card.geometry().bottom() - 1, 10)

    def test_extra_printers_can_be_reached_by_vertical_scrolling(self):
        window = self.window
        self.show_at(1008, 700)
        self.add_printer(5, "Z Fifth printer")
        self.settle()
        scroll = window.dashboard_scroll
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
        self.assert_contained(window.cards["extra-5"], scroll.viewport())

        self.show_at(1920, 1080)
        self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
        self.assert_contained(window.cards["extra-5"], scroll.viewport())

    def test_compact_navigation_pages_and_dialog_controls_remain_accessible(self):
        from PyQt5.QtWidgets import (
            QCheckBox, QDialog, QInputDialog, QPushButton, QScrollArea, QTabWidget,
        )
        from polarprintstation.commission_dialog import CommissionDialog
        from polarprintstation.widgets import PrinterEditor

        window = self.window
        self.show_at(1008, 700)
        with patch.object(QInputDialog, "getText", return_value=("operator passphrase", True)):
            window.mode.click()
        self.settle()
        self.assertTrue(window.maintenance)
        for control in (*window.nav.values(), window.mode, window.change_password, window.update_check):
            self.assert_contained(control, window.rail)
            self.assertGreaterEqual(control.width(), control.sizeHint().width(), control.text())

        window.nav[1].click()
        self.settle()
        panel = window.prep.findChild(QScrollArea)
        self.assertEqual(panel.horizontalScrollBar().maximum(), 0)
        for title in ("Import STL or OBJ", "Add onboard job to queue", "Slice and export G-code"):
            control = next(button for button in panel.findChildren(QPushButton) if button.text() == title)
            panel.ensureWidgetVisible(control)
            self.assert_contained(control, panel.viewport())

        window.nav[2].click()
        window.queue_commission.show()
        self.settle()
        for control in (*window.queue_buttons.values(), window.queue_commission, window.delete_finished):
            self.assert_contained(control, window.stack.currentWidget())

        window._open_printer("extra-4")
        self.settle()
        for control in window.detail.controls.values():
            if control.isVisible():
                self.assert_contained(control, window.stack.currentWidget())

        def inspect_dialog(dialog):
            dialog.show()
            self.settle()
            self.assertLessEqual(dialog.width(), window.width())
            self.assertLessEqual(dialog.size().height(), window.height())
            for control in dialog.findChildren(QPushButton) + dialog.findChildren(QCheckBox):
                if control.isVisible():
                    self.assert_contained(control, dialog)
                    self.assertGreaterEqual(control.width(), control.sizeHint().width(), control.text())
            return QDialog.Rejected

        with patch.object(QDialog, "exec_", inspect_dialog):
            window._manage()
        editor = PrinterEditor(None, window.network, window)
        self.addCleanup(editor.close)
        inspect_dialog(editor)
        commissioning = CommissionDialog(window, lambda: window.views["extra-4"], lambda _: None,
                                         lambda: None, lambda _: None, lambda: False,
                                         refresh_status=lambda: None)
        self.addCleanup(commissioning.close)
        tabs = commissioning.findChild(QTabWidget)
        for index in range(tabs.count()):
            tabs.setCurrentIndex(index)
            inspect_dialog(commissioning)
        if commissioning.heading.fontMetrics().horizontalAdvance(commissioning.heading.text()) > commissioning.heading.width():
            self.assertEqual(commissioning.heading.toolTip(), commissioning.heading.text())
