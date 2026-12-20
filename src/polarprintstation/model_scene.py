"""Immutable preview geometry, camera math and the software depth buffer."""

from dataclasses import dataclass
from math import cos, pi, sin

import numpy as np


@dataclass(frozen=True)
class Surface:
    faces: np.ndarray
    normals: np.ndarray
    colors: np.ndarray

    @classmethod
    def from_faces(cls, faces, color):
        faces = np.asarray(faces, dtype=np.float32).reshape(-1, 3, 3)
        normals = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])
        length = np.linalg.norm(normals, axis=1)
        np.divide(normals, length[:, None], out=normals, where=length[:, None] > 0)
        colors = np.broadcast_to(np.asarray(color, dtype=np.float32), (len(faces), 3))
        for buffer in (faces, normals, colors):
            buffer.setflags(write=False)
        return cls(faces, normals, colors)


def simplify_faces(faces, target=1800):
    """Cluster welded vertices within each connected component for software display."""
    if len(faces) <= target:
        return faces
    vertices, index = np.unique(faces.reshape(-1, 3), axis=0, return_inverse=True)
    index = index.reshape(-1, 3)
    parent = list(range(len(vertices)))

    def root(value):
        while parent[value] != value:
            parent[value] = parent[parent[value]]
            value = parent[value]
        return value

    for a, b, c in index.tolist():
        first = root(a)
        parent[root(b)] = first
        parent[root(c)] = first

    labels = [root(vertex) for vertex in index[:, 0].tolist()]
    order = np.argsort(labels, kind="stable")
    groups = np.split(order, np.flatnonzero(np.diff(np.asarray(labels)[order])) + 1)
    simplified = []
    for group in groups:
        subset = faces[group]
        budget = max(32, round(target * len(group) / len(faces)))
        if len(group) <= budget:
            simplified.append(subset)
            continue
        points = subset.reshape(-1, 3)
        lower, upper = points.min(axis=0), points.max(axis=0)
        extent = max(float((upper - lower).max()), 1e-6)
        candidate = subset
        # A coarser cell remaps adjacent triangles rather than removing unrelated faces.
        for divisions in (48, 32, 24, 16, 12, 8, 6, 4):
            cells, ids, counts = np.unique(np.floor((points - lower) * divisions / extent).astype(np.int32),
                                           axis=0, return_inverse=True, return_counts=True)
            ids = ids.reshape(-1)
            joined = np.zeros((len(cells), 3), dtype=np.float32)
            np.add.at(joined, ids, points)
            joined /= counts[:, None]
            for axis in range(3):
                if upper[axis] > lower[axis]:
                    for limit in (lower[axis], upper[axis]):
                        joined[ids[points[:, axis] == limit], axis] = limit
            index_faces = ids.reshape(-1, 3)
            distinct = (index_faces[:, 0] != index_faces[:, 1]) & (index_faces[:, 1] != index_faces[:, 2]) & (
                index_faces[:, 2] != index_faces[:, 0])
            index_faces = index_faces[distinct]
            _, first_faces = np.unique(np.sort(index_faces, axis=1), axis=0, return_index=True)
            proposal = joined[index_faces[np.sort(first_faces)]]
            if len(proposal) >= min(4, len(subset)):
                candidate = proposal
                if len(candidate) <= budget:
                    break
        simplified.append(candidate)
    return np.concatenate(simplified)


@dataclass(frozen=True)
class ModelScene:
    full: Surface
    fallback: Surface
    bounds: tuple

    @classmethod
    def from_mesh(cls, mesh):
        full = Surface.from_faces(mesh.facets, (79, 180, 170))
        display = simplify_faces(full.faces)
        fallback = full if display is full.faces else Surface.from_faces(display, (79, 180, 170))
        lower, upper = mesh.bounds
        return cls(full, fallback, (lower, upper))


def plate_surfaces(diameter):
    if not diameter:
        return ()
    radius = diameter / 2
    ring = [(radius * cos(i * pi / 32), radius * sin(i * pi / 32), 0) for i in range(64)]
    disk = Surface.from_faces([((0, 0, 0), ring[i - 1], ring[i]) for i in range(64)], (39, 64, 76))

    def stripe(start, end, axis, width, height=0.01):
        x, y = start
        nx, ny = end
        dx, dy = (width, 0) if axis == 0 else (0, width)
        a, b, c, d = (x - dx, y - dy, height), (nx - dx, ny - dy, height), (
            nx + dx, ny + dy, height), (x + dx, y + dy, height)
        return ((a, b, c), (a, c, d))

    grid = []
    for position in range(20, int(radius), 20):
        for value in (-position, position):
            limit = max(0, radius**2 - (abs(value) + 0.23)**2)**0.5
            grid.extend(stripe((value, -limit), (value, limit), 0, 0.23))
            grid.extend(stripe((-limit, value), (limit, value), 1, 0.23))
    clamp = radius * 0.995
    return (disk, Surface.from_faces(grid, (63, 88, 100)),
            Surface.from_faces(stripe((-clamp, 0), (clamp, 0), 1, 0.36, 0.02), (195, 104, 94)),
            Surface.from_faces(stripe((0, -clamp), (0, clamp), 0, 0.36, 0.02), (119, 184, 133)))


class CameraView:
    views = {"Isometric": (-0.70, 0.59), "Top": (0, pi / 2), "Front": (0, 0), "Side": (pi / 2, 0)}

    def __init__(self):
        self.target = np.zeros(3, dtype=np.float32)
        self.radius = 1
        self.preset("Isometric")
        self.fit()

    def preset(self, name):
        self.yaw, self.pitch = self.views[name]

    def fit(self, bounds=None, diameter=0):
        lower, upper = bounds if bounds else ((0, 0, 0), (0, 0, 0))
        if diameter:
            radius = diameter / 2
            lower = np.minimum(lower, (-radius, -radius, 0))
            upper = np.maximum(upper, (radius, radius, 0))
        lower, upper = np.asarray(lower), np.asarray(upper)
        self.target = np.asarray((lower + upper) / 2, dtype=np.float32)
        self.radius = max(1, float(np.linalg.norm(upper - lower) / 2))
        self.zoom = 1.0
        self.pan = np.zeros(2, dtype=np.float32)

    def orbit(self, dx, dy):
        self.yaw += dx * 0.013
        self.pitch = max(-pi / 2, min(pi / 2, self.pitch + dy * 0.013))

    def basis(self):
        c, s = cos(self.yaw), sin(self.yaw)
        a, b = cos(self.pitch), sin(self.pitch)
        return np.asarray(((c, -s, 0), (s * b, c * b, -a), (s * a, c * a, b)), dtype=np.float32)

    def scale(self, width, height):
        return 0.45 * min(width, height) * self.zoom / self.radius

    def projection(self, points, width, height):
        projected = (points - self.target) @ self.basis().T
        projected[..., :2] *= self.scale(width, height)
        projected[..., :2] += (np.array((width, height)) / 2 + self.pan * (width, height))
        return projected


def raster_image(surfaces, camera, width, height, warning=False):
    image = np.empty((height, width, 3), dtype=np.uint8)
    image[:] = (11, 20, 29)
    depth = np.full((height, width), -np.inf, dtype=np.float32)
    light = np.asarray((-0.31, -0.45, 0.84), dtype=np.float32)
    # Use camera-space normals and a two-sided material for imported mixed winding.
    basis = camera.basis()
    for surface in surfaces:
        triangles = camera.projection(surface.faces, width, height)
        normal = surface.normals @ basis.T
        normal *= np.where(normal[:, 2:3] >= 0, 1, -1)
        shade = 0.48 + 0.52 * np.maximum(0, normal @ light)
        color = surface.colors if not warning else surface.colors * (1.7, 0.56, 0.44)
        colors = np.clip(color * shade[:, None], 0, 255).astype(np.uint8)
        lows = np.maximum(0, np.floor(triangles[:, :, :2].min(axis=1))).astype(int)
        highs = np.minimum((width - 1, height - 1), np.ceil(triangles[:, :, :2].max(axis=1))).astype(int)
        for face, low, high, rgb in zip(triangles, lows, highs, colors):
            x0, y0 = low
            x1, y1 = high
            if x0 > x1 or y0 > y1:
                continue
            a, b, c = face
            u, v = b - a, c - a
            area = u[0] * v[1] - u[1] * v[0]
            if abs(area) < 1e-6:
                continue
            x = np.arange(x0, x1 + 1)[None, :] + 0.5 - a[0]
            y = np.arange(y0, y1 + 1)[:, None] + 0.5 - a[1]
            w1 = (x * v[1] - y * v[0]) / area
            w2 = (y * u[0] - x * u[1]) / area
            z = a[2] + w1 * u[2] + w2 * v[2]
            region = depth[y0:y1 + 1, x0:x1 + 1]
            visible = (w1 >= -1e-6) & (w2 >= -1e-6) & (w1 + w2 <= 1.000001) & (z > region)
            region[visible] = z[visible]
            image[y0:y1 + 1, x0:x1 + 1][visible] = rgb
        # Only the model (the first surface) takes the out-of-bounds material.
        warning = False
    return image
