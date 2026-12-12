"""Guardrails for calibrated, independently staged yaw correction (no PSD2Live)."""
import sys
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import pout_yaw as yaw


class StagingTests(unittest.TestCase):
    def test_candidate_failure_preserves_original_session(self):
        client = MagicMock()
        with patch.object(Path, 'mkdir'), patch.object(yaw, 'session'), \
                patch.object(yaw, '_stage', side_effect=ValueError('unsupported mesh')):
            result = yaw.correct(client, 'inferredId', '.', 'tool')
        self.assertEqual(result['status'], 'skipped')
        self.assertIn('unsupported mesh', result['reason'])
        self.assertEqual([args[0][0] for args in client.call.call_args_list], ['project_save_as'])
        client.edit.assert_not_called()

    def test_rejected_candidate_is_never_opened_in_main_session(self):
        def fail_after_edit(*args):
            args[-1]['edited_keyforms'] = 3
            raise ValueError('candidate readback failed')
        client = MagicMock()
        with patch.object(Path, 'mkdir'), patch.object(yaw, 'session'), \
                patch.object(yaw, '_stage', side_effect=fail_after_edit):
            result = yaw.correct(client, 'inferredId', '.', 'tool')
        self.assertEqual(result['status'], 'rejected')
        self.assertEqual([args[0][0] for args in client.call.call_args_list], ['project_save_as'])

    def test_ambiguous_adoption_failure_reopens_baseline(self):
        client = MagicMock()
        client.call.side_effect = [({}, []), RuntimeError('open acknowledgment lost'), ({}, [])]
        with patch.object(Path, 'mkdir'), patch.object(yaw, 'session'), patch.object(yaw, '_stage'):
            result = yaw.correct(client, 'inferredId', '.', 'tool')
        self.assertEqual(result['status'], 'rejected')
        self.assertEqual(Path(client.call.call_args_list[-1].args[1]['path']).name, 'baseline.psd2live')

    def test_unconfirmed_recovery_aborts(self):
        client = MagicMock()
        client.call.side_effect = [({}, []), RuntimeError('open failed'), RuntimeError('recovery failed')]
        with patch.object(Path, 'mkdir'), patch.object(yaw, 'session'), patch.object(yaw, '_stage'):
            with self.assertRaisesRegex(RuntimeError, 'recovery failed'):
                yaw.correct(client, 'inferredId', '.', 'tool')

    def test_all_combination_keys_seeded_and_verified_before_deformation(self):
        client = MagicMock()
        client.edit.return_value = {'geometry_diagnostics': {'safe': True, 'violations': []}}
        axes = {yaw.SIZE: [0, 1], yaw.SHOW: [0, 1]}
        rest = np.array([[0., 0.], [10., 0.], [0., 10.]])
        tri = [[0, 1, 2]]
        common = {'parent': 'warp:p', 'static': {}, 'channels': [], 'part': 'p', 'visible': True}
        initial = {**common, 'axes': axes, 'forms': 4}
        keys, ys, sizes = [-1, 0, 1], [-1, 0, 1], [0, 1]
        seeded_axes = {yaw.X: keys, yaw.Y: ys, **axes}
        seeded = {**common, 'axes': seeded_axes, 'forms': 36}

        def probe(c, mesh, poses, directory):
            rows = [{'vertices': rest.tolist(), 'opacity': p[yaw.SHOW]} for p in poses]
            return {'uv': [[0, 0], [1, 0], [0, 1]], 'triangles': tri, 'poses': rows}, np.zeros((10, 10))

        moments = {(x, y, s): {'angle': (x * 20 if y != 1 else 0), 'aspect': 1.3, 'symmetry': 1}
                   for x, y, s in product(keys, ys, sizes)}
        params = [dict(id=name, min=0, max=1, default=int(name == yaw.SIZE))
                  for name in (yaw.X, yaw.Y, yaw.SIZE, yaw.SHOW)]
        with patch.object(yaw, '_inspect', side_effect=[initial, seeded, seeded]), \
                patch.object(yaw, '_topology', return_value=(rest, tri)), \
                patch.object(yaw, 'paged', return_value=params), \
                patch.object(yaw, '_axis_values', side_effect=[keys, ys]), \
                patch.object(yaw, '_probe', side_effect=probe), \
                patch.object(yaw, '_measure', return_value=moments), \
                patch.object(yaw, '_gate'), patch.object(yaw, '_calibrate'), \
                patch.object(yaw, 'vertex_deltas', return_value=np.zeros_like(rest)), \
                patch.object(yaw, '_verify') as verify:
            yaw._stage(client, Path('baseline.psd2live'), 'dynamic', Path('.'), {})

        seeded_keys, edited = set(), set()
        all_keys = set(product(keys, ys, sizes, [0, 1]))
        for call in client.edit.call_args_list:
            tool = call.args[0]
            if tool == 'project_open':
                continue
            changes = call.kwargs['changes']
            for change in changes:
                key = tuple(change['key'][a] for a in (yaw.X, yaw.Y, yaw.SIZE, yaw.SHOW))
                if tool == 'keyform_apply':
                    self.assertFalse(edited)
                    self.assertEqual(change['op'], 'seed')
                    self.assertLessEqual(len(changes), 12)
                    seeded_keys.add(key)
                else:
                    self.assertEqual(tool, 'rig_deform')
                    self.assertEqual(seeded_keys, all_keys)
                    self.assertLessEqual(len(changes), 8)
                    self.assertEqual([op['selection']['indices'] for op in change['operations']], [[0], [1], [2]])
                    edited.add(key)
        expected = {key for key in all_keys if key[0] and key[1] != 1}
        self.assertEqual(edited, expected)
        self.assertEqual(verify.call_args.args[-1], {k[:3] for k in all_keys - expected})

    def test_incomplete_seeded_lattice_blocks_all_yaw_deformation(self):
        client = MagicMock()
        axes = {yaw.SIZE: [0, 1]}
        rest = np.array([[0., 0.], [10., 0.], [0., 10.]])
        info = {'axes': axes, 'forms': 2}
        params = [dict(id=yaw.X, min=-1, default=0, max=1), dict(id=yaw.Y, min=-1, default=0, max=1),
                  dict(id=yaw.SIZE, min=0, default=1, max=1), dict(id=yaw.SHOW, min=0, default=0, max=1)]
        def probe(c, mesh, poses, directory):
            doc = {'uv': [[0, 0], [1, 0], [0, 1]], 'triangles': [[0, 1, 2]],
                   'poses': [{'vertices': rest.tolist(), 'opacity': p[yaw.SHOW]} for p in poses]}
            return doc, np.zeros((10, 10))
        moments = {(x, y, s): {'angle': 20., 'aspect': 1.3, 'symmetry': 1.}
                   for x, y, s in product([-1, 0, 1], [-1, 0, 1], [0, 1])}
        with patch.object(yaw, '_inspect', return_value=info), patch.object(yaw, '_topology', return_value=(rest, [[0, 1, 2]])), \
                patch.object(yaw, 'paged', return_value=params), patch.object(yaw, '_axis_values', return_value=[-1, 0, 1]), \
                patch.object(yaw, '_probe', side_effect=probe), \
                patch.object(yaw, '_measure', return_value=moments), patch.object(yaw, '_gate'), patch.object(yaw, '_calibrate'), \
                patch.object(yaw, '_correctable', return_value=True), patch.object(yaw, 'vertex_deltas', return_value=np.zeros_like(rest)):
            with self.assertRaisesRegex(ValueError, 'axes|lattice|keyform'):
                yaw._stage(client, Path('baseline.psd2live'), 'dynamic', Path('.'), {})
        self.assertNotIn('rig_deform', [call.args[0] for call in client.edit.call_args_list])


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.rest = np.array([[0., 0.], [10., 0.], [0., 10.]])
        self.triangles = [[0, 1, 2]]
        self.pose = {yaw.X: 0., yaw.Y: 0., yaw.SIZE: 1., yaw.SHOW: 1.}
        self.old = np.array([[20., 30.], [120., 35.], [15., 140.]])
        self.base = {'uv': [[0, 0]] * 3, 'triangles': self.triangles, 'texture': 'atlas.png',
                     'invariants': {}, 'poses': [{'vertices': self.old.tolist(), 'opacity': 1.}]}
        self.correspondence = {'supported': True, 'reason': 'ok', 'mapping': [0, 1, 2],
                               'transform': [[10., 0.], [0., 11.], [20., 30.]]}

    def test_indexed_calibration_checks_deltas_then_reopens_baseline(self):
        signatures = np.array([[.010 * (i + 1), .006 * ((i % 3) - 1)] for i in range(3)])
        predicted = (signatures * np.ptp(self.rest, axis=0)) @ np.array([[10., 0.], [0., 11.]])
        after = {**self.base, 'poses': [{'vertices': (self.old + predicted).tolist(), 'opacity': 1.}]}
        client = MagicMock()
        client.edit.return_value = {'geometry_diagnostics': {'safe': True, 'violations': []}}
        stats = {}
        with patch.object(yaw, 'identity_correspondence', return_value=self.correspondence), \
                patch.object(yaw, '_probe', return_value=(after, None)), \
                patch.object(yaw, '_topology', return_value=(self.rest, self.triangles)):
            yaw._calibrate(client, Path('baseline.psd2live'), 'mesh', self.rest, self.triangles,
                           self.base, self.pose, Path('.'), stats)
        self.assertLess(stats['calibration']['max_residual_px'], 1e-9)
        self.assertEqual([call.args[0] for call in client.edit.call_args_list], ['rig_deform', 'project_open'])

    def test_wrong_core_index_response_blocks_candidate(self):
        signatures = np.array([[.010 * (i + 1), .006 * ((i % 3) - 1)] for i in range(3)])
        predicted = (signatures * np.ptp(self.rest, axis=0)) @ np.array([[10., 0.], [0., 11.]])
        after = {**self.base, 'poses': [{'vertices': (self.old + predicted[[1, 0, 2]]).tolist(), 'opacity': 1.}]}
        client = MagicMock()
        client.edit.return_value = {'geometry_diagnostics': {'safe': True, 'violations': []}}
        with patch.object(yaw, 'identity_correspondence', return_value=self.correspondence), \
                patch.object(yaw, '_probe', return_value=(after, None)):
            with self.assertRaisesRegex(ValueError, 'calibration residual'):
                yaw._calibrate(client, Path('baseline.psd2live'), 'mesh', self.rest, self.triangles,
                               self.base, self.pose, Path('.'), {})
        self.assertEqual([call.args[0] for call in client.edit.call_args_list], ['rig_deform'])


class MeasurementAndVerificationTests(unittest.TestCase):
    def test_gate_requires_paired_contours_and_mirror_shape(self):
        sizes, xs = [0, 1], [-1, 0, 1]
        measured = {(x, 0, s): {'angle': x * 25, 'aspect': 1.3, 'symmetry': 1}
                    for x in xs for s in sizes}
        with patch.object(yaw, 'registered_mirror_iou', return_value=.95):
            yaw._gate(measured, xs, 0, 0, sizes)
        measured[0, 0, 0]['symmetry'] = .84
        with self.assertRaisesRegex(ValueError, 'Neutral contour'):
            yaw._gate(measured, xs, 0, 0, sizes)
        measured[0, 0, 0]['symmetry'] = 1
        measured[-1, 0, 1]['angle'] *= -1
        with patch.object(yaw, 'registered_mirror_iou', return_value=.95):
            with self.assertRaisesRegex(ValueError, 'wrong-side lean'):
                yaw._gate(measured, xs, 0, 0, sizes)
        measured[-1, 0, 1]['angle'] *= -1
        with patch.object(yaw, 'registered_mirror_iou', return_value=.86):
            with self.assertRaisesRegex(ValueError, 'mirror IoU'):
                yaw._gate(measured, xs, 0, 0, sizes)

    def test_unfixed_small_size_aborts_adoption(self):
        poses = [{yaw.X: 1, yaw.Y: 0, yaw.SIZE: s, yaw.SHOW: 1} for s in [0, 1]]
        mesh = {'vertices': [[0, 0], [1, 0], [0, 1]], 'opacity': 1}
        doc = {'uv': [], 'triangles': [[0, 1, 2]], 'texture': 'atlas.png', 'invariants': {}, 'poses': [mesh] * 2}
        m = {'angle': 22., 'center': np.zeros(2), 'aspect': 1.4}
        before = {(1, 0, s): m for s in [0, 1]}
        after = {key: {**m, 'angle': -22.} for key in before}
        after[1, 0, 0]['angle'] = -8.
        report = {}
        authored = {(1, 0, 0), (1, 0, 1)}
        with self.assertRaisesRegex(ValueError, 'mirror-angle validation'):
            yaw._verify(doc, doc, before, after, poses, 0, 1, report, authored)
        self.assertAlmostEqual(report['max_angle_error_deg'], 14.)
        self.assertAlmostEqual(report['max_key_angle_error_deg'], 14.)

    def test_interpolation_checks_direction_not_exact_mirror_angle(self):
        poses = [{yaw.X: x, yaw.Y: 0, yaw.SIZE: 1, yaw.SHOW: 1} for x in [.5, 1.]]
        mesh = {'vertices': [[0, 0], [1, 0], [0, 1]], 'opacity': 1}
        doc = {'uv': [], 'triangles': [[0, 1, 2]], 'texture': 'atlas.png', 'invariants': {}, 'poses': [mesh] * 2}
        before = {(x, 0, 1): {'angle': 20., 'center': np.zeros(2), 'aspect': 1.3} for x in [.5, 1.]}
        after = {(.5, 0, 1): {'angle': -15., 'center': np.zeros(2), 'aspect': 1.3},
                 (1, 0, 1): {'angle': -20., 'center': np.zeros(2), 'aspect': 1.3}}
        report = {}
        yaw._verify(doc, doc, before, after, poses, 0, 1, report, {(1, 0, 1)})
        self.assertAlmostEqual(report['max_interpolated_angle_error_deg'], 5.)
        self.assertEqual(report['interpolated_direction_checks'], 1)
        self.assertEqual(report['max_key_angle_error_deg'], 0.)

        after[.5, 0, 1]['angle'] = 15.
        with self.assertRaisesRegex(ValueError, 'wrong-side lean'):
            yaw._verify(doc, doc, before, after, poses, 0, 1, {}, {(1, 0, 1)})


if __name__ == '__main__':
    unittest.main()
