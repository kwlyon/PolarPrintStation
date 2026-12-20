#!/usr/bin/env python3
"""Measure the software preview or a Qt OpenGL VBO in an isolated process."""

import argparse
from pathlib import Path
import platform
from statistics import median
from time import monotonic

import numpy as np

from polarprintstation.mesh import read_mesh
from polarprintstation.model_scene import CameraView, ModelScene, plate_surfaces, raster_image


VERTEX_SHADER = """
attribute vec3 position;
attribute vec3 normal;
attribute vec3 color;
uniform vec3 center;
uniform vec3 right_axis;
uniform vec3 down_axis;
uniform vec3 closer_axis;
uniform vec3 clip_scale;
varying vec3 shaded;
void main() {
    vec3 point = position - center;
    vec3 projected = vec3(dot(right_axis, point), dot(down_axis, point), dot(closer_axis, point));
    vec3 n = vec3(dot(right_axis, normal), dot(down_axis, normal), dot(closer_axis, normal));
    if (n.z < 0.0) n = -n;
    float light = 0.48 + 0.52 * max(0.0, dot(n, vec3(-0.31, -0.45, 0.84)));
    shaded = color * light;
    gl_Position = vec4(projected * clip_scale, 1.0);
}
"""

FRAGMENT_SHADER = """
#ifdef GL_ES
precision mediump float;
#endif
varying vec3 shaded;
void main() { gl_FragColor = vec4(shaded, 1.0); }
"""


def percentiles(times):
    return f"median {median(times) * 1000:.1f} ms, p95 {np.percentile(times, 95) * 1000:.1f} ms"


def benchmark_software(surfaces, camera, frames, width, height):
    # Match the software viewport's interactive resolution.
    scale = min(1, 340 / max(width, height))
    times = []
    for _ in range(frames + 4):
        camera.orbit(3, 0)
        before = monotonic()
        raster_image(surfaces, camera, round(width * scale), round(height * scale))
        times.append(monotonic() - before)
    print(f"Software rasterization, excluding Qt paint and composition: {percentiles(times[4:])}")


def benchmark_opengl(surfaces, camera, frames, width, height):
    from PyQt5.QtCore import QTimer
    from PyQt5.QtGui import QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram, QSurfaceFormat, QVector3D
    from PyQt5.QtWidgets import QApplication, QOpenGLWidget
    from OpenGL import GL

    class View(QOpenGLWidget):
        def __init__(self):
            super().__init__()
            self.times = []
            self.last_swap = None
            self.buffer = None
            self.shader = None
            self.renderer = ""
            self.error = ""
            self.frameSwapped.connect(self.after_swap)
            surface = QSurfaceFormat()
            surface.setRenderableType(QSurfaceFormat.OpenGL)
            surface.setVersion(2, 1)
            surface.setDepthBufferSize(24)
            surface.setSamples(4)
            self.setFormat(surface)
            self.resize(width, height)

        def initializeGL(self):
            try:
                self.renderer = (GL.glGetString(GL.GL_RENDERER) or b"unknown").decode(errors="replace")
                self.shader = QOpenGLShaderProgram(self)
                if not (self.shader.addShaderFromSourceCode(QOpenGLShader.Vertex, VERTEX_SHADER)
                        and self.shader.addShaderFromSourceCode(QOpenGLShader.Fragment, FRAGMENT_SHADER)
                        and self.shader.link()):
                    raise RuntimeError(self.shader.log())
                before = monotonic()
                vertices = []
                for surface in surfaces:
                    points = surface.faces.reshape(-1, 3)
                    normals = np.repeat(surface.normals, 3, axis=0)
                    colors = np.repeat(surface.colors / 255, 3, axis=0)
                    vertices.append(np.concatenate((points, normals, colors), axis=1))
                packed = np.concatenate(vertices).astype(np.float32, copy=False)
                self.count = len(packed)
                self.buffer = QOpenGLBuffer()
                if not self.buffer.create() or not self.buffer.bind():
                    raise RuntimeError("Could not allocate a vertex buffer")
                self.buffer.allocate(packed.tobytes(), packed.nbytes)
                self.buffer.release()
                print(f"OpenGL renderer {self.renderer}, VBO {packed.nbytes / 2**20:.1f} MiB, "
                      f"packed and uploaded in {(monotonic() - before) * 1000:.1f} ms")
            except Exception as error:
                self.error = str(error)
                app.exit(1)

        def paintGL(self):
            if self.buffer is None or self.error:
                return
            try:
                GL.glClearColor(11 / 255, 20 / 255, 29 / 255, 1)
                GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
                GL.glEnable(GL.GL_DEPTH_TEST)
                self.shader.bind()
                self.buffer.bind()
                for attribute, offset in (("position", 0), ("normal", 12), ("color", 24)):
                    self.shader.enableAttributeArray(attribute)
                    self.shader.setAttributeBuffer(attribute, GL.GL_FLOAT, offset, 3, 36)
                basis = camera.basis()
                pixels = camera.scale(self.width(), self.height())
                uniforms = (camera.target, *basis,
                            (2 * pixels / self.width(), -2 * pixels / self.height(), -0.9 / camera.radius))
                for name, values in zip(("center", "right_axis", "down_axis", "closer_axis", "clip_scale"), uniforms):
                    self.shader.setUniformValue(name, QVector3D(*(float(value) for value in values)))
                GL.glDrawArrays(GL.GL_TRIANGLES, 0, self.count)
                for name in ("position", "normal", "color"):
                    self.shader.disableAttributeArray(name)
                self.buffer.release()
                self.shader.release()
            except Exception as error:
                self.error = str(error)
                app.exit(1)

        def after_swap(self):
            current = monotonic()
            if self.last_swap is not None:
                self.times.append(current - self.last_swap)
            self.last_swap = current
            if len(self.times) >= frames + 4:
                app.quit()
                return
            camera.orbit(3, 0)
            self.update()

        def dispose(self):
            if self.isValid() and self.buffer is not None:
                self.makeCurrent()
                self.buffer.destroy()
                self.shader.removeAllShaders()
                self.doneCurrent()
            self.close()

    app = QApplication(["model-preview-benchmark"])
    view = View()
    QTimer.singleShot(30_000, app.quit)
    QTimer.singleShot(0, view.show)
    app.exec_()
    view.dispose()
    if view.error or len(view.times) < frames + 4:
        raise SystemExit(view.error or "The OpenGL widget could not present the requested frames.")
    print(f"OpenGL swap-to-swap timings: {percentiles(view.times[4:])}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("--backend", choices=("software", "opengl"), default="software")
    parser.add_argument("--frames", type=int, default=120, choices=range(5, 601), metavar="5–600")
    parser.add_argument("--diameter", type=float, default=0, help="Show a measured build plate, in mm")
    args = parser.parse_args()
    before = monotonic()
    mesh = read_mesh(args.model).transformed()
    scene = ModelScene.from_mesh(mesh)
    print(f"{platform.system()} {platform.machine()}: {len(scene.full.faces):,} total faces, "
          f"{len(scene.fallback.faces):,} software faces, {(monotonic() - before) * 1000:.1f} ms preparation")
    camera = CameraView()
    camera.fit(scene.bounds)
    plate = plate_surfaces(args.diameter)
    if args.backend == "software":
        benchmark_software((scene.fallback, *plate), camera, args.frames, 560, 400)
    else:
        try:
            benchmark_opengl((scene.full, *plate), camera, args.frames, 560, 400)
        except ImportError as error:
            raise SystemExit(f"OpenGL benchmark requires Qt and PyOpenGL. On the Pi use python3-opengl. {error}")


if __name__ == "__main__":
    main()
