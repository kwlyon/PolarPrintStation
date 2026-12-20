from dataclasses import replace
from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from polarprintstation.cura_profiles import automatic_cura_profile
from polarprintstation.mesh import Mesh, read_mesh
from polarprintstation.model_profiles import NativeSlicingProfile
from polarprintstation.slicing import Toolpath
from qt_test_support import dispose_widget, styled_application


MODERN = NativeSlicingProfile("p", "fixture", "17.10.11", "320 Radius", "320radius.cfg", 185, 135)
LEGACY = replace(MODERN, firmware="1.4.01")
LEGACY_STOCK = ("layerThickness=250\ninitialLayerThickness=310\nfilamentDiameter=1750\n"
                "extrusionWidth=420\nautoCenter=0\nposx=47000\nposy=0\n")


class CuraProfileTests(unittest.TestCase):
    def test_geometry_dimensions_and_preview_only_output_definitions(self):
        modern = automatic_cura_profile(MODERN)
        self.assertEqual((modern.layer, modern.first_layer, modern.offset), (0.32, 0.34, (50, 0, 0)))
        with TemporaryDirectory() as directory:
            machine, extruder = modern.write_definitions(Path(directory))
            settings = json.loads(machine.read_text(encoding="utf-8"))["overrides"]
            self.assertEqual(settings["machine_width"]["default_value"], 185)
            self.assertEqual(settings["machine_height"]["default_value"], 135)
            self.assertTrue(settings["machine_center_is_zero"]["default_value"])
            self.assertEqual(settings["machine_shape"]["default_value"], "elliptic")
            self.assertIn("PREVIEW ONLY", settings["machine_start_gcode"]["default_value"])
            material = json.loads(extruder.read_text(encoding="utf-8"))["overrides"]
            self.assertEqual(material["material_diameter"]["default_value"], 1.75)

    def test_legacy_reads_stock_and_rejects_unknown_placement(self):
        legacy = automatic_cura_profile(LEGACY, LEGACY_STOCK)
        self.assertEqual((legacy.layer, legacy.first_layer, legacy.width, legacy.offset),
                         (0.25, 0.31, 0.42, (47, 0, 0)))
        with self.assertRaisesRegex(ValueError, "autoCenter"):
            automatic_cura_profile(LEGACY, LEGACY_STOCK.replace("autoCenter=0", "autoCenter=1"))
        with self.assertRaisesRegex(ValueError, "known Polar3D"):
            automatic_cura_profile(LEGACY)

    @unittest.skipUnless(find_spec("PyQt5"), "PyQt5 UI not installed")
    def test_automatic_export_supplies_definitions_and_applies_profile_placement(self):
        from PyQt5.QtWidgets import QFileDialog
        from polarprintstation.preparation import Preparation

        styled_application(self)
        calls = []
        with TemporaryDirectory() as directory:
            path = Path(directory)
            widget = Preparation(path, lambda *args: calls.append(args),
                                 lambda *args: None, lambda *args: None, lambda *args: None)
            try:
                widget.set_maintenance(True)
                widget.set_printers([("Polar fixture", ("p", 185, 135, MODERN.name, (MODERN,)))])
                widget.printer.setCurrentIndex(1)
                widget.model = Mesh((((0, 0, 0), (2, 0, 0), (0, 2, 1)),))
                self.assertTrue(widget.cura_override.isHidden())
                self.assertEqual(widget.layer.value(), 0.32)
                with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path / "part.gcode"), "")):
                    widget.export_gcode()
                work, ready, _ = calls.pop()

                def fake_cura(program, machine, model, output, settings, extruder, *, cancel):
                    self.assertEqual(program, "CuraEngine")
                    self.assertTrue(machine.is_file() and extruder.is_file())
                    self.assertEqual(read_mesh(model).bounds, ((49, -1, 0), (51, 1, 1)))
                    return Toolpath(None, None, {})

                with patch("polarprintstation.preparation.run_cura", side_effect=fake_cura) as engine:
                    result = work()
                    self.assertEqual(result[1], "")
                    engine.assert_called_once()
                ready(result)
            finally:
                dispose_widget(widget)
