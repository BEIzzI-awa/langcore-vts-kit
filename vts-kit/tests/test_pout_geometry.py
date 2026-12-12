"""Synthetic tests for the isolated, atlas-alpha pout probe (no model assets)."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
from pout_geometry import identity_correspondence, measure, registered_mirror_iou, vertex_deltas


REST = np.array([[0., 0.], [32., 0.], [32., 32.], [0., 32.]])
UV = np.array([[0., 1.], [1., 1.], [1., 0.], [0., 0.]])
TRI = np.array([[0, 1, 2], [0, 2, 3]])


def disk():
    y, x = np.mgrid[:32, :32]
    return (255 * ((x - 14.5)**2 + (y - 15.5)**2 < 12**2)).astype(np.uint8)


class SilhouetteTests(unittest.TestCase):
    def test_uv_origin_atlas_threshold_and_center(self):
        # A translucent region in an unrelated atlas tile must not count. The
        # target tile is the right half; its top-left corner is not mesh center.
        alpha = np.full((32, 64), 70, dtype=np.uint8)
        alpha[:, :32] = 255
        alpha[2:10, 34:50] = 71
        uv = UV * [0.5, 1] + [0.5, 0]
        m = measure(REST + [73, -21], uv, TRI, alpha)
        np.testing.assert_allclose(m['center'], [83, -15])
        self.assertAlmostEqual(m['angle'], 0)
        self.assertAlmostEqual(m['symmetry'], 1)
        self.assertGreater(m['aspect'], 1.99)

    def test_actual_triangles_and_shared_edge_union(self):
        alpha = np.full((32, 32), 255, dtype=np.uint8)
        one = measure(REST, UV, TRI[:1], alpha)
        self.assertGreater(one['center'][0], 20)
        self.assertLess(one['center'][1], 12)
        two = measure(REST, UV, TRI, alpha)
        dup = measure(REST, UV, np.vstack((TRI, TRI[:, ::-1])), alpha)
        np.testing.assert_allclose(two['center'], [16, 16])
        np.testing.assert_allclose(dup['cov'], two['cov'])

    def test_asymmetry_is_not_inferred_from_aspect(self):
        a = disk()
        self.assertEqual(measure(REST, UV, TRI, a)['symmetry'], 1)
        a[:14, 17:] = 0  # asymmetric artwork, same square mesh and UVs
        m = measure(REST, UV, TRI, a)
        self.assertLess(m['aspect'], 1.4)
        self.assertLess(m['symmetry'], .92)

    def test_shear_flips_same_pose_angle_around_visible_center(self):
        # Off-center artwork and a non-axis-aligned native basis catch incorrect
        # center choice, transposition and double-flipping native Y.
        alpha = disk()
        alpha[2:8, 8:15] = 255
        posed = REST @ np.array([[1.2, .15], [.6, .95]]) + [37, 51]
        native = REST @ np.array([[.2, -.9], [1.3, .25]])
        m = measure(posed, UV, TRI, alpha)
        expected = np.zeros_like(posed)
        expected[:, 0] = -2 * m['cov'][0, 1] / m['cov'][1, 1] * (posed[:, 1] - m['center'][1])
        d = vertex_deltas(native, [1., 1.], posed, m, full_pose=posed)
        # Independent forward model for MCP normalized translation.
        world = (d * np.ptp(native, axis=0)) @ np.linalg.solve(
            np.stack((native[1] - native[0], native[3] - native[0])),
            np.stack((posed[1] - posed[0], posed[3] - posed[0])))
        np.testing.assert_allclose(world, expected, atol=1e-12)
        after = measure(posed + world, UV, TRI, alpha)
        np.testing.assert_allclose(after['center'], m['center'], atol=.06)
        self.assertAlmostEqual(after['angle'], -m['angle'], delta=.35)

    def test_active_bounds_prevent_undershooting_small_keyform(self):
        scale = np.array([.62, .55])
        native_to_canvas = np.array([[1., 0.], [.6, 1.]])
        full = REST - REST.mean(axis=0)
        posed = (full * scale) @ native_to_canvas + [20, 20]
        full_pose = full @ native_to_canvas + [20, 20]
        m = measure(posed, UV, TRI, disk())
        correct = vertex_deltas(REST, scale, posed, m, full_pose=full_pose)
        desired = np.zeros_like(posed)
        desired[:, 0] = (-2 * m['cov'][0, 1] / m['cov'][1, 1]) * (posed[:, 1] - m['center'][1])
        self.assertGreater(np.ptp(desired[:, 0]), 1.)
        active_bounds = np.ptp(REST, axis=0) * scale
        actual = (correct * active_bounds) @ native_to_canvas
        np.testing.assert_allclose(actual, desired, atol=1e-12)

        # Same desired movement at full-size, evaluated at corresponding
        # heights. Scaling its covariance xy compensates for the Y extent.
        full_measurement = {'center': m['center'].copy(), 'cov': m['cov'].copy()}
        full_measurement['center'][1] = (m['center'][1] - 20) / scale[1] + 20
        full_measurement['cov'][0, 1] *= scale[1]
        full_measurement['cov'][1, 0] *= scale[1]
        full_delta = vertex_deltas(REST, [1., 1.], full_pose, full_measurement, full_pose=full_pose)
        self.assertFalse(np.allclose(correct, full_delta))
        np.testing.assert_allclose(correct * scale, full_delta, atol=1e-12)
        # The old full-size edit units applied to the small key yield 62%.
        legacy_actual = (full_delta * active_bounds) @ native_to_canvas
        np.testing.assert_allclose(legacy_actual, desired * .62, atol=1e-12)

    def test_pair_mirror_iou_registers_translation_without_rescaling(self):
        atlas = disk()
        left = REST @ np.array([[1., 0.], [-.65, 1.]])
        right = left * [-1, 1] + [170, -132]
        def silhouette(points):
            return measure(points, UV, TRI, atlas, retain_mask=True)
        self.assertAlmostEqual(registered_mirror_iou(silhouette(left), silhouette(right)), 1., delta=.01)
        self.assertLess(registered_mirror_iou(silhouette(left), silhouette(right * [1, 1.4])), .85)
        with self.assertRaisesRegex(ValueError, 'mirror IoU unavailable'):
            registered_mirror_iou(silhouette(left), measure(right, UV, TRI, atlas))

    def test_identity_correspondence_requires_unique_like_indexed_vertices(self):
        rest = np.array([[0., 0.], [4., .3], [8., 0.], [9., 4.], [7., 8.],
                         [3., 9.], [-.5, 6.], [-1., 2.], [2.5, 4.5]])
        transform = np.array([[138., -8.], [.5, 109.]])
        core = rest @ transform + [-69, -1096]
        report = identity_correspondence(rest, core)
        self.assertTrue(report['supported'], report)
        self.assertEqual(report['mapping'], list(range(9)))
        self.assertLess(report['max_residual_px'], 1e-8)
        self.assertGreater(report['runner_up_max_residual_px'], .5)

        # A real exporter permutation is detectable, but this implementation
        # deliberately refuses automatic remapping instead of guessing it.
        permuted = identity_correspondence(rest, core[[2, 1, 0, 5, 4, 3, 8, 7, 6]])
        self.assertFalse(permuted['supported'])
        self.assertIn('not identity', permuted['reason'])

        # A square has affine symmetries: zero error alone is not identity proof.
        square = identity_correspondence(REST, REST @ transform + [20, 30])
        self.assertFalse(square['supported'])
        self.assertTrue('ambiguous' in square['reason'] or 'not identity' in square['reason'])

    def test_refuse_invalid_or_unreliable_measurements(self):
        a = disk()
        for p, u, tri, tex in [
            (REST * 1e4, UV, TRI, a), (REST, UV + .1, TRI, a),
            (REST, UV, [[0, 1, 4]], a), (REST, UV, [[1, 1, 2]], a),
            (REST, UV, TRI, np.zeros_like(a)), (REST, UV, TRI, a.astype(float)),
            (REST, UV, TRI, np.full((2, 2), 255, dtype=np.uint8)),
        ]:
            with self.subTest(), self.assertRaises(ValueError):
                measure(p, u, tri, tex)
        m = measure(REST, UV, TRI, a)
        for r, scale, p in [(REST, [0, 1], REST), (REST * [0, 1], [1, 1], REST),
                            (REST, [1, 1], REST * [1, 1e-8]),
                            (REST, [1, 1], REST + [[0, 0], [0, 0], [30, 0], [0, 0]])]:
            with self.subTest(), self.assertRaises(ValueError):
                vertex_deltas(r, scale, p, m, full_pose=REST)


if __name__ == '__main__':
    unittest.main()
