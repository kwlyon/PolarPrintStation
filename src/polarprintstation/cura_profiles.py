"""Experimental Cura 5 definitions for previewing original Polar3D models."""

from dataclasses import dataclass
import json
import re

from .protocol import SUPPORT_FIRMWARE, SUPPORT_VARIANTS


@dataclass(frozen=True)
class CuraProfile:
    diameter: float
    height: float
    layer: float
    first_layer: float
    filament: float
    width: float
    offset: tuple

    def write_definitions(self, folder):
        machine_name = "polar3d_preview"
        extruder_name = "polar3d_preview_extruder"
        machine = folder / (machine_name + ".def.json")
        extruder = folder / (extruder_name + ".def.json")
        machine_settings = {
            "machine_width": self.diameter, "machine_depth": self.diameter,
            "machine_height": self.height, "machine_shape": "elliptic",
            "machine_center_is_zero": True, "machine_heated_bed": False,
            "machine_extruder_count": 1,
            "machine_start_gcode": "; EXPERIMENTAL PREVIEW ONLY - DO NOT SEND TO A POLAR3D PRINTER",
            "machine_end_gcode": "; End experimental preview",
            "material_print_temp_prepend": False, "material_bed_temp_prepend": False,
            "layer_height_0": self.first_layer, "center_object": False,
        }
        extrusion_settings = {
            "material_diameter": self.filament, "machine_nozzle_size": 0.4,
            "line_width": self.width, "wall_line_width": self.width,
            "wall_line_width_0": self.width, "wall_line_width_x": self.width,
            "infill_line_width": self.width, "skin_line_width": self.width,
        }
        for path, name, parent, metadata, settings in (
            (machine, "Original Polar3D (preview only)", "fdmprinter",
             {"type": "machine", "machine_extruder_trains": {"0": extruder_name}}, machine_settings),
            (extruder, "Original Polar3D single extruder (preview only)", "fdmextruder",
             {"type": "extruder", "machine": machine_name, "position": "0"}, extrusion_settings),
        ):
            definition = dict(name=name, version=2, inherits=parent, metadata=metadata,
                              overrides={key: {"default_value": value} for key, value in settings.items()})
            path.write_text(json.dumps(definition, indent=2), encoding="utf-8")
        return machine, extruder


def automatic_cura_profile(native, legacy_stock=None):
    name, _ = SUPPORT_VARIANTS.get(native.name, (native.name, False))
    layer_name, placement = name.split()
    if native.firmware in {SUPPORT_FIRMWARE, "demo-1"}:
        layer = int(layer_name) / 1000
        offset = (50.0 if placement == "Radius" else 0.0, 0.0, 0.0)
        return CuraProfile(native.diameter, native.height, layer, 0.30 if layer == 0.2 else 0.34,
                           1.75, 0.40, offset)
    if native.firmware != "1.4.01" or legacy_stock is None:
        raise ValueError("A known Polar3D preset is required for automatic Cura definitions")

    def setting(key, low, high):
        values = re.findall(rf"(?m)^[ \t]*{key}[ \t]*=[ \t]*(-?\d+)[ \t]*\r?$", legacy_stock)
        if len(values) != 1 or not low <= int(values[0]) <= high:
            raise ValueError(f"Legacy preset has missing or unsupported {key}")
        return int(values[0]) / 1000

    setting("autoCenter", 0, 0)
    offset = (setting("posx", -200000, 200000), setting("posy", -200000, 200000), 0.0)
    return CuraProfile(native.diameter, native.height, setting("layerThickness", 50, 800),
                       setting("initialLayerThickness", 50, 800), setting("filamentDiameter", 1000, 3000),
                       setting("extrusionWidth", 200, 800), offset)
