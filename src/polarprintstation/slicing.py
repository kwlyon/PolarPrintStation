"""Export-only CuraEngine integration. Slicer output has no printer route."""

from dataclasses import dataclass
from pathlib import Path
import math
import os
import re
import subprocess
import tempfile


@dataclass(frozen=True)
class SliceSettings:
    layer: float = 0.2
    infill: int = 20
    pattern: str = "grid"
    walls: int = 2
    temperature: int = 195
    speed: int = 40
    supports: bool = False
    adhesion: str = "none"

    def options(self):
        if not (0.05 <= self.layer <= 0.8 and 0 <= self.infill <= 100 and 1 <= self.walls <= 12
                and 100 <= self.temperature <= 340 and 5 <= self.speed <= 300):
            raise ValueError("One or more slicer settings are out of range")
        if self.pattern not in {"grid", "lines", "gyroid", "triangles"} or self.adhesion not in {
                "none", "brim", "skirt", "raft"}:
            raise ValueError("Invalid infill pattern or adhesion option")
        return {
            "layer_height": self.layer, "infill_sparse_density": self.infill,
            "infill_pattern": self.pattern, "wall_line_count": self.walls,
            "material_print_temperature": self.temperature, "speed_print": self.speed,
            "support_enable": str(self.supports).lower(), "adhesion_type": self.adhesion,
        }


def cura_command(executable, definition, model, output, settings, extruder=None):
    definition = Path(definition)
    if not definition.is_file() or not definition.name.endswith(".json"):
        raise ValueError("Choose a local Cura machine definition JSON")
    model, output = Path(model), Path(output)
    if model.suffix.lower() != ".stl" or output.suffix.lower() != ".gcode":
        raise ValueError("CuraEngine consumes staged STL and exports G-code")
    command = [str(executable), "slice", "-j", str(definition.resolve()), "-o", str(output.resolve())]
    command.extend(part for key, value in settings.options().items() for part in ("-s", f"{key}={value}"))
    if extruder:
        extruder = Path(extruder)
        if not extruder.is_file() or extruder.suffix != ".json":
            raise ValueError("Choose a local Cura extruder definition JSON")
        command.extend(["-e0", "-j", str(extruder.resolve())])
    return [*command, "-l", str(model.resolve())]


def run_cura(executable, definition, model, output, settings, extruder=None):
    output = Path(output)
    if not output.is_absolute():
        output = output.resolve()
    with tempfile.TemporaryDirectory(prefix="polar-cura-", dir=output.parent) as scratch:
        target = Path(scratch) / "sliced.gcode"
        command = cura_command(executable, definition, model, target, settings, extruder)
        env = os.environ.copy()
        previous = env.get("CURA_ENGINE_SEARCH_PATH", "")
        search = [str(Path(definition).resolve().parent)]
        if extruder:
            search.append(str(Path(extruder).resolve().parent))
        if previous:
            search.append(previous)
        env["CURA_ENGINE_SEARCH_PATH"] = os.pathsep.join(search)
        with tempfile.TemporaryFile() as log:
            result = subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT,
                                    timeout=180, check=False, stdin=subprocess.DEVNULL)
            if result.returncode or not target.is_file() or not target.stat().st_size:
                log.seek(max(0, log.tell() - 1800))
                message = log.read().decode(errors="replace").strip()
                raise RuntimeError(f"CuraEngine did not produce G-code. {message}")
        preview = inspect_toolpath(target)
        target.replace(output)
        return preview


@dataclass(frozen=True)
class Toolpath:
    seconds: float | None
    filament_mm: float | None
    layers: dict


def inspect_toolpath(path):
    seconds = filament = None
    layer = 0
    absolute = True
    extrusion_absolute = True
    x = y = z = e = 0.0
    moves = 0
    layers = {}
    parser = re.compile(r"([XYZE])\s*(-?(?:\d+(?:\.\d*)?|\.\d+))", re.I)
    with Path(path).open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if line.startswith(";LAYER:"):
                try:
                    layer = int(line.split(":", 1)[1])
                except ValueError:
                    continue
            elif line.startswith(";TIME:"):
                try:
                    value = float(line.split(":", 1)[1])
                    seconds = value if math.isfinite(value) and value >= 0 else None
                except ValueError:
                    continue
            elif line.startswith(";Filament used:"):
                match = re.match(r"\s*(\d+(?:\.\d+)?)\s*(mm|m)\b", line.split(":", 1)[1])
                if match:
                    filament = float(match[1]) * (1000 if match[2] == "m" else 1)
            line = line.partition(";")[0].strip().upper()
            command = line.split(maxsplit=1)[0] if line else ""
            if command in {"G90", "G91"}:
                absolute = command == "G90"
            elif command in {"M82", "M83"}:
                extrusion_absolute = command == "M82"
            elif command == "G92":
                fields = {axis: float(value) for axis, value in parser.findall(line)}
                x, y, z, e = (fields.get(axis, old) for axis, old in zip("XYZE", (x, y, z, e)))
            elif command in {"G0", "G1"} and moves < 100000:
                fields = {axis: float(value) for axis, value in parser.findall(line)}
                if any(not math.isfinite(value) or abs(value) > 1e7 for value in fields.values()):
                    continue
                nx, ny, nz, ne = (
                    fields[axis] + (0 if mode else old) if axis in fields else old
                    for axis, old, mode in zip("XYZE", (x, y, z, e),
                                                (absolute, absolute, absolute, extrusion_absolute)))
                if ne > e and (nx != x or ny != y):
                    layers.setdefault(layer, []).append((x, y, nx, ny))
                    moves += 1
                x, y, z, e = nx, ny, nz, ne
    return Toolpath(seconds, filament, layers)
