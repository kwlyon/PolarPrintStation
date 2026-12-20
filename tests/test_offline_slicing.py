"""Exercise the local slicer lifecycle without Cura or a printer."""

from importlib.util import find_spec
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

from polarprintstation.mesh import Mesh
from polarprintstation.slicing import (
    SliceCanceled, SliceSettings, Toolpath, cura_diagnostics, inspect_toolpath, run_cura,
)
from qt_test_support import dispose_widget, styled_application


class OfflineSlicingTest(unittest.TestCase):
    def test_missing_engine_and_distribution_version_banner(self):
        with self.assertRaisesRegex(ValueError, "CuraEngine is unavailable"):
            run_cura("no-such-polarprintstation-slicer", "", "", "output.gcode", SliceSettings())
        with patch("polarprintstation.slicing.subprocess.run",
                   return_value=subprocess.CompletedProcess([], 0, "", "Cura_SteamEngine version 5.0.0\n")):
            self.assertIn("CuraEngine 5.0.0", cura_diagnostics(sys.executable))

    def test_cancel_running_engine_and_preserve_existing_output(self):
        with TemporaryDirectory() as directory, ThreadPoolExecutor() as pool:
            root = Path(directory)
            started = root / "started"
            output = root / "part.gcode"
            output.write_text("existing result", encoding="utf-8")
            command = [sys.executable, "-c",
                       "from pathlib import Path; import sys, time; Path(sys.argv[1]).touch(); time.sleep(60)",
                       str(started)]
            cancel = Event()
            with patch("polarprintstation.slicing.cura_command", return_value=command):
                future = pool.submit(run_cura, sys.executable, root / "test.json", root / "part.stl",
                                     output, SliceSettings(), cancel=cancel)
                try:
                    deadline = monotonic() + 5
                    while not started.exists() and not future.done() and monotonic() < deadline:
                        sleep(0.02)
                    self.assertTrue(started.exists())
                finally:
                    cancel.set()
                with self.assertRaisesRegex(SliceCanceled, "Slicing canceled"):
                    future.result(timeout=4)
            self.assertEqual(output.read_text(encoding="utf-8"), "existing result")
            self.assertEqual(sorted(path.name for path in root.iterdir()), ["part.gcode", "started"])

    def test_failure_and_travel_preview(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "part.gcode"
            with patch("polarprintstation.slicing.cura_command",
                       return_value=[sys.executable, "-c", "raise SystemExit('sample slicing failure')"]):
                with self.assertRaisesRegex(RuntimeError, "sample slicing failure"):
                    run_cura(sys.executable, root / "test.json", root / "part.stl", output, SliceSettings())
            self.assertFalse(output.exists())
            output.write_text("M83\n;LAYER:0\nG0 X3 Y2\nG1 X5 E0.5\n;LAYER:1\nG0 X4\nG1 X6 E0.5\n",
                              encoding="utf-8")
            preview = inspect_toolpath(output)
            self.assertEqual(preview.layer_numbers, (0, 1))
            self.assertEqual(preview.travel[0], [(0, 0, 3, 2)])
            self.assertEqual(preview.layers[1], [(4, 2, 6, 2)])
            with patch("polarprintstation.slicing.PREVIEW_MOVES", 1):
                preview = inspect_toolpath(output)
                self.assertTrue(preview.truncated)
                self.assertEqual(preview.layer_numbers, (0, 1))

    @unittest.skipUnless(find_spec("PyQt5"), "PyQt5 UI not installed")
    def test_student_export_is_inaccessible_and_changes_discard_late_slice(self):
        from PyQt5.QtWidgets import QFileDialog
        from polarprintstation.preparation import Preparation

        styled_application(self)
        callbacks = []
        with TemporaryDirectory() as directory:
            root = Path(directory)
            widget = Preparation(root, lambda *args: callbacks.append(args),
                                 lambda *args: None, lambda *args: None, lambda *args: None)
            try:
                widget.model = Mesh((((0, 0, 0), (1, 0, 0), (0, 1, 1)),))
                widget.definition.setText(str(root / "test.json"))
                with patch.object(QFileDialog, "getSaveFileName",
                                  return_value=(str(root / "part.gcode"), "")) as choose:
                    widget.export_gcode()
                    choose.assert_not_called()
                    widget.set_maintenance(True)
                    widget.custom_cura.setChecked(True)
                    widget.export_gcode()
                _, ready, _ = callbacks.pop()
                cancellation = widget.slice_cancel
                widget.infill.setValue(50)
                self.assertTrue(cancellation.is_set())
                ready((Toolpath(1, 2, {0: [(0, 0, 1, 1)]}, layer_numbers=(0,)), ""))
                self.assertIsNone(widget.toolpath_info)
                self.assertTrue(widget.layers.isHidden())
                self.assertTrue(widget.export_button.isEnabled())
            finally:
                dispose_widget(widget)

    @unittest.skipUnless(find_spec("PyQt5"), "PyQt5 UI not installed")
    def test_preview_coalesces_rapid_transform_changes(self):
        from polarprintstation.preparation import Preparation

        styled_application(self)
        callbacks = []
        with TemporaryDirectory() as directory:
            widget = Preparation(Path(directory), lambda *args: callbacks.append(args),
                                 lambda *args: None, lambda *args: None, lambda *args: None)
            try:
                widget.model = Mesh((((0, 0, 0), (1, 0, 0), (0, 1, 1)),))
                widget.refresh_preview()
                for size in (125, 200, 300):
                    widget.scale.setValue(size)
                    widget.refresh_preview()
                self.assertEqual(len(callbacks), 1)
                operation, ready, _ = callbacks.pop()
                ready(operation())
                self.assertIsNone(widget.preview.scene)
                self.assertEqual(len(callbacks), 1)
                operation, ready, _ = callbacks.pop()
                ready(operation())
                self.assertEqual(widget.preview.scene.bounds, ((-1.5, -1.5, 0), (1.5, 1.5, 3)))
                self.assertFalse(widget.preview_active)
            finally:
                dispose_widget(widget)
