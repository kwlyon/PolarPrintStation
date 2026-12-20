"""Bounded STL/OBJ import, rigid transforms and circular-bed validation."""

from dataclasses import dataclass
from math import cos, hypot, isfinite, radians, sin
from pathlib import Path
import re
from struct import Struct

from .transport import MaxUpload

Triangle = Struct("<12fH")
Count = Struct("<I")
MaxTriangles = 500_000
Vertex = tuple[float, float, float]
Facet = tuple[Vertex, Vertex, Vertex]


def vertex(values):
    xyz = tuple(float(value) for value in values)
    if len(xyz) != 3 or any(not isfinite(value) or abs(value) > 1_000_000 for value in xyz):
        raise ValueError("Model has invalid coordinates")
    return xyz


@dataclass(frozen=True)
class Mesh:
    facets: tuple[Facet, ...]

    @property
    def bounds(self):
        mins = [float("inf")] * 3
        maxs = [-float("inf")] * 3
        for facet in self.facets:
            for point in facet:
                for axis, value in enumerate(point):
                    mins[axis] = min(mins[axis], value)
                    maxs[axis] = max(maxs[axis], value)
        return tuple(mins), tuple(maxs)

    @property
    def dimensions(self):
        low, high = self.bounds
        return tuple(b - a for a, b in zip(low, high))

    def validate(self, diameter, height):
        if not diameter or not height or diameter <= 0 or height <= 0:
            raise ValueError("A measured circular build volume is required")
        low, high = self.bounds
        if low[2] < -1e-4:
            raise ValueError("Model extends below the build plate")
        if high[2] > height + 1e-4:
            raise ValueError(f"Model extends outside the build height of {height:g} mm")
        if any(hypot(x, y) > diameter / 2 + 1e-4 for facet in self.facets for x, y, z in facet):
            raise ValueError(f"Model extends outside the circular plate of diameter {diameter:g} mm")

    def transformed(self, scale=1.0, angles=(0, 0, 0), offset=(0, 0, 0), center=True, drop=None):
        scales = (scale,) * 3 if isinstance(scale, (int, float)) else scale
        if len(scales) != 3 or any(not isfinite(factor) or not 0 < factor <= 10 for factor in scales):
            raise ValueError("Each model scale must be greater than zero and at most 1000%")
        if any(not isfinite(value) for value in (*angles, *offset)):
            raise ValueError("Model transforms must be finite")
        cx, cy, cz = (cos(radians(value)) for value in angles)
        sx, sy, sz = (sin(radians(value)) for value in angles)

        def rotate(point):
            x, y, z = (value * factor for value, factor in zip(point, scales))
            y, z = y * cx - z * sx, y * sx + z * cx
            x, z = x * cy + z * sy, -x * sy + z * cy
            return x * cz - y * sz, x * sz + y * cz, z

        transformed = Mesh(tuple(tuple(rotate(point) for point in facet) for facet in self.facets))
        if drop is None:
            drop = center
        if center or drop:
            low, high = transformed.bounds
            if center:
                offset = (offset[0] - (low[0] + high[0]) / 2,
                          offset[1] - (low[1] + high[1]) / 2, offset[2])
            if drop:
                offset = (*offset[:2], offset[2] - low[2])
        if not any(offset):
            return transformed
        return Mesh(tuple(tuple((x + offset[0], y + offset[1], z + offset[2]) for x, y, z in facet)
                          for facet in transformed.facets))


def read_mesh(path):
    path = Path(path)
    size = path.stat().st_size
    if not 0 < size <= MaxUpload:
        raise ValueError("Model size must be between 1 byte and 100 MiB")
    suffix = path.suffix.lower()
    if suffix not in {".stl", ".obj"}:
        raise ValueError("Select an STL or OBJ model")
    facets = []
    if suffix == ".stl" and size >= 84:
        with path.open("rb") as stream:
            header = stream.read(84)
            count = Count.unpack(header[80:84])[0]
            if size == 84 + count * Triangle.size:
                if not 0 < count <= MaxTriangles:
                    raise ValueError("STL must contain 1–500,000 triangles")
                for _ in range(count):
                    record = Triangle.unpack(stream.read(Triangle.size))
                    facets.append(tuple(vertex(record[i:i + 3]) for i in (3, 6, 9)))
                return Mesh(tuple(facets))
    vertices = []
    with path.open("rb") as stream:
        for raw in stream:
            if len(raw) > 32768:
                raise ValueError("Model contains an invalid line")
            fields = raw.decode("utf-8", "strict").partition("#")[0].strip().split()
            if not fields:
                continue
            if suffix == ".stl" and fields[0].casefold() == "vertex":
                vertices.append(vertex(fields[1:4]))
                if len(vertices) == 3:
                    facets.append(tuple(vertices))
                    vertices.clear()
            elif suffix == ".obj" and fields[0] == "v":
                vertices.append(vertex(fields[1:4]))
                if len(vertices) > 3 * MaxTriangles:
                    raise ValueError("Model has too many vertices")
            elif suffix == ".obj" and fields[0] == "f":
                indices = []
                for field in fields[1:]:
                    index = int(field.split("/")[0])
                    index = index - 1 if index > 0 else len(vertices) + index if index < 0 else -1
                    if not 0 <= index < len(vertices):
                        raise ValueError("OBJ contains an invalid face index")
                    indices.append(index)
                for i in range(1, len(indices) - 1):
                    facets.append(tuple(vertices[index] for index in (indices[0], indices[i], indices[i + 1])))
            if len(facets) > MaxTriangles:
                raise ValueError("Model has more than 500,000 triangles")
    if not facets or (suffix == ".stl" and vertices):
        raise ValueError("Model contains no complete triangles or ends with an incomplete facet")
    return Mesh(tuple(facets))


def write_stl(path, mesh):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(b"PolarPrintStation".ljust(80, b"\0"))
            stream.write(Count.pack(len(mesh.facets)))
            for facet in mesh.facets:
                ax, ay, az = (facet[1][i] - facet[0][i] for i in range(3))
                bx, by, bz = (facet[2][i] - facet[0][i] for i in range(3))
                normal = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
                length = hypot(*normal)
                normal = tuple(value / length for value in normal) if length else (0, 0, 0)
                stream.write(Triangle.pack(*normal, *facet[0], *facet[1], *facet[2], 0))
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def staged_name(stem, job_id):
    clean = re.sub(r"[^A-Za-z0-9_.-]+", "-", stem).strip(".-")[:60] or "model"
    return f"{job_id[:12]}-{clean}.stl"
