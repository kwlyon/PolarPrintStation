from math import pi
from unittest import TestCase

import numpy as np

from polarprintstation.mesh import Mesh
from polarprintstation.model_scene import CameraView, ModelScene, Surface, raster_image, simplify_faces


class SceneTest(TestCase):
    def test_depth_buffer_hides_the_far_face_in_either_draw_order(self):
        far = Surface.from_faces([((-1, -1, 0), (1, -1, 0), (0, 1, 0))], (200, 0, 0))
        near = Surface.from_faces([((-1, -1, 1), (1, -1, 1), (0, 1, 1))], (0, 200, 0))
        camera = CameraView()
        camera.preset("Top")
        camera.fit(((-1, -1, 0), (1, 1, 1)))
        first = raster_image((far, near), camera, 80, 80)
        second = raster_image((near, far), camera, 80, 80)
        np.testing.assert_array_equal(first, second)
        self.assertGreater(first[40, 40, 1], 100)
        self.assertEqual(first[40, 40, 0], 0)

    def test_preview_lod_remaps_connected_faces_and_keeps_a_detached_piece(self):
        faces = []
        for x in range(40):
            for y in range(40):
                a, b, c, d = (x, y, 0), (x + 1, y, 0), (x + 1, y + 1, 0), (x, y + 1, 0)
                faces.extend(((a, b, c), (a, c, d)))
        detached = ((0, 0, 3), (1, 0, 3), (0, 1, 3))
        mesh = Mesh(tuple([*faces, detached]))
        scene = ModelScene.from_mesh(mesh)
        self.assertEqual(len(scene.full.faces), 3201)
        self.assertLess(len(scene.fallback.faces), 1800)
        self.assertTrue(any(np.array_equal(face, detached) for face in scene.fallback.faces))
        np.testing.assert_array_equal(scene.fallback.faces, simplify_faces(scene.full.faces))
        self.assertEqual(mesh.facets[-1], detached)

    def test_orbit_and_zoom_leave_source_geometry_untouched(self):
        facet = ((0, 0, 0), (1, 0, 0), (0, 1, 1))
        mesh = Mesh((facet,))
        scene = ModelScene.from_mesh(mesh)
        camera = CameraView()
        camera.fit(scene.bounds)
        initial = camera.projection(scene.full.faces, 90, 65)
        camera.orbit(20, 800)
        camera.zoom = 2
        self.assertEqual(camera.pitch, pi / 2)
        self.assertFalse(np.array_equal(initial, camera.projection(scene.full.faces, 90, 65)))
        self.assertEqual(mesh.facets, (facet,))

    def test_axis_scale_center_and_drop_are_independent(self):
        mesh = Mesh((((1, 1, 2), (2, 1, 2), (1, 3, 3)),))
        scaled = mesh.transformed((2, 3, 4), center=False, drop=True)
        self.assertEqual(scaled.bounds, ((2, 3, 0), (4, 9, 4)))
        centered = mesh.transformed(center=True, drop=False)
        self.assertEqual(centered.bounds, ((-0.5, -1, 2), (0.5, 1, 3)))
        outside = mesh.transformed(center=True, offset=(0, 0, -1))
        with self.assertRaisesRegex(ValueError, "below the build plate"):
            outside.validate(190, 140)
