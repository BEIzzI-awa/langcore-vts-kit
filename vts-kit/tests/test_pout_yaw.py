"""Guardrails around read-only yaw diagnosis, without launching PSD2Live."""
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import pout_yaw as yaw


class DiagnosisTests(unittest.TestCase):
    def setUp(self):
        self.client = MagicMock()
        self.client.call.return_value = ({'axes': {yaw.SIZE: [0, 1]}, 'forms': 4}, [])
        params = [dict(id=yaw.X, min=-45, default=0, max=45),
                  dict(id=yaw.Y, default=0), dict(id=yaw.SHOW, max=1)]
        self.params = params
        self.samples = {'poses': [{'vertices': i, 'opacity': 1} for i in range(6)], 'uv': [], 'triangles': []}
        self.moments = [{'angle': angle, 'aspect': 1.3, 'symmetry': 1}
                        for angle in (-25, 0, 25, -25, 0, 25)]

    def diagnose(self, mirror=1, probe_failure=None):
        with patch.object(yaw, 'paged', return_value=self.params), \
                patch.object(yaw, '_probe', return_value=(self.samples, None), side_effect=probe_failure) as probe, \
                patch.object(yaw, 'measure', side_effect=self.moments), \
                patch.object(yaw, 'registered_mirror_iou', side_effect=mirror if isinstance(mirror, Exception) else None,
                             return_value=mirror):
            report = yaw.diagnose(self.client, 'dynamic', 'export', 'work/pout-yaw')
        self.client.call.assert_called_once_with('workspace_inspect', {'target': 'mesh:dynamic'})
        self.client.edit.assert_not_called()
        self.client.state.assert_not_called()
        return report, probe

    def test_sufficient_contours_still_skip_without_editable_identity_and_key_cells(self):
        report, probe = self.diagnose()
        self.assertEqual(report['status'], 'skipped')
        self.assertEqual(report['reason'], 'vertex correspondence unproven; editable keyform topology unavailable')
        self.assertEqual(report['gate'], 'passed')
        self.assertEqual([row['endpoint_mirror_iou'] for row in report['contours']], [1, 1])
        self.assertEqual(probe.call_args.args[1], [{yaw.X: x, yaw.Y: 0, yaw.SIZE: sz, yaw.SHOW: 1}
                                                  for sz in (0, 1) for x in (-45, 0, 45)])

    def test_shape_mismatch_rejected_even_when_neutral_and_angles_pass(self):
        report, _ = self.diagnose(mirror=.86)
        self.assertEqual(report['status'], 'skipped')
        self.assertEqual(report['gate'], 'failed')
        self.assertIn('Yaw endpoint registered mirror IoU', report['contours'][0]['detail'])

    def test_comparison_unavailable_never_falls_back_to_neutral_check(self):
        report, _ = self.diagnose(mirror=ValueError('endpoint mirror IoU unavailable: missing measured masks'))
        self.assertEqual(report['status'], 'skipped')
        self.assertEqual(report['gate'], 'unavailable')
        self.assertIn('missing measured masks', report['diagnostic_error'])

    def test_export_probe_failure_does_not_change_project_identity(self):
        report, _ = self.diagnose(probe_failure=OSError('export missing'))
        self.assertEqual(report['status'], 'skipped')
        self.assertEqual(report['gate'], 'unavailable')
        self.assertIn('export missing', report['diagnostic_error'])

    def test_gate_requires_neutral_symmetry_and_correct_endpoint_signs(self):
        left, neutral, right = self.moments[:3]
        with self.assertRaisesRegex(ValueError, 'Neutral contour'):
            yaw._gate({**neutral, 'symmetry': .84}, left, right, 1., 1)
        with self.assertRaisesRegex(ValueError, 'paired wrong-side lean'):
            yaw._gate(neutral, {**left, 'angle': 25}, right, 1., 1)
        with self.assertRaisesRegex(ValueError, 'registered mirror IoU'):
            yaw._gate(neutral, left, right, np.nan, 1)


if __name__ == '__main__':
    unittest.main()
