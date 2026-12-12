"""Unit tests for generic normal-mouth / separate-pout opacity gating."""
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import p2l_steps as steps


ROWS = [
    {"layer": "mouth_closed", "tags": ["mouth", "closed"], "how": "rule"},
    {"layer": "mouth_cavity", "tags": ["mouth", "open"], "how": "rule"},
    {"layer": "mouth_pout", "tags": ["studio_pout"], "how": "rule"},
    {"layer": "custom_smile", "tags": ["mouth", "open"], "how": "guess: group"},
]
MESHES = {
    "mouth_closed": "Closed",
    "mouth_cavity": "Cavity",
    "mouth_pout": "Pout",
    "custom_smile": "Custom",
}


def info(open_values=(0.0, 0.05, 1.0), press_values=(-1.0, 0.0, 1.0)):
    return {
        "channels": [{
            "channel": "opacity",
            "value": "1.0",
            "axes": {
                "ParamMouthOpenY": list(open_values),
                "ParamMouthPressLipOpen": list(press_values),
            },
        }]
    }


class PoutOpacityTests(unittest.TestCase):
    def test_only_rule_classified_ordinary_mouth_meshes_are_selected(self):
        self.assertEqual(
            steps._ordinary_mouth_meshes(MESHES, ROWS),
            [("mouth_closed", "Closed"), ("mouth_cavity", "Cavity")],
        )

    def test_full_cross_product_is_extended_across_pucker_keys(self):
        client = MagicMock()
        # Two ordinary meshes plus the pout preflight inspection.
        client.call.side_effect = [
            ({"channels": []}, []),
            (info(), []),
            (info((0.0, 1.0), (-1.0, 1.0)), []),
        ]

        inspected, changes = steps._opacity_gate_changes(client, MESHES, ROWS, "Pout")

        self.assertEqual([r["layer"] for r in inspected], ["mouth_closed", "mouth_cavity"])
        # closed: 3*3*4, cavity: 2*2*4, pout: 4
        self.assertEqual(len(changes), 36 + 16 + 4)
        custom_targets = [c for c in changes if c["target"] == "mesh:Custom"]
        self.assertEqual(custom_targets, [])

        closed = [c for c in changes if c["target"] == "mesh:Closed"]
        self.assertEqual(len(closed), 36)
        source_keys = {
            tuple(sorted(c["from"].items()))
            for c in closed if c["op"] == "copy"
        }
        expected_sources = {
            tuple(sorted({"ParamMouthOpenY": o, "ParamMouthPressLipOpen": p}.items()))
            for o in (0.0, 0.05, 1.0) for p in (-1.0, 0.0, 1.0)
        }
        self.assertEqual(source_keys, expected_sources)

        for change in closed:
            pucker = change["key"][steps.st.POUT_TOGGLE]
            if pucker in (0.0, 0.45):
                self.assertEqual(change["op"], "copy")
                self.assertEqual(change["channels"], ["opacity"])
                self.assertEqual(
                    {k: v for k, v in change["key"].items() if k != steps.st.POUT_TOGGLE},
                    change["from"],
                )
            else:
                self.assertEqual(change["op"], "set")
                self.assertEqual(change["channels"], {"opacity": 0.0})

        pout = [c for c in changes if c["target"] == "mesh:Pout"]
        self.assertEqual(
            [(c["key"][steps.st.POUT_TOGGLE], c["channels"]["opacity"]) for c in pout],
            [(0.0, 0.0), (0.45, 0.0), (0.5, 1.0), (1.0, 1.0)],
        )

    def test_existing_pucker_track_is_rejected_before_any_write(self):
        client = MagicMock()
        bad = info()
        bad["channels"][0]["axes"][steps.st.POUT_TOGGLE] = [0.0, 1.0]
        # The pout preflight is read first; the ordinary mesh must be tested as well.
        client.call.side_effect = [(bad, []), ({"channels": []}, [])]

        result = steps.rig_pout_opacity(client, MESHES, ROWS, "Pout")

        self.assertEqual(result["status"], "skipped")
        self.assertIn("pucker", result["error"])
        client.edit.assert_not_called()

    def test_guessed_or_custom_only_mouths_are_skipped_without_write(self):
        client = MagicMock()
        rows = [ROWS[-1], ROWS[2]]

        result = steps.rig_pout_opacity(client, MESHES, rows, "Pout")

        self.assertEqual(result["status"], "skipped")
        self.assertIn("no confidently classified", result["error"])
        client.call.assert_not_called()
        client.edit.assert_not_called()

    def test_empty_axis_is_rejected_before_any_write(self):
        client = MagicMock()
        bad = info()
        bad["channels"][0]["axes"]["ParamMouthOpenY"] = []
        client.call.side_effect = [({"channels": []}, []), (bad, [])]
        result = steps.rig_pout_opacity(client, MESHES, ROWS, "Pout")
        self.assertEqual(result["status"], "skipped")
        self.assertIn("empty", result["error"])
        client.edit.assert_not_called()

    def test_pout_existing_opacity_track_is_rejected_before_any_write(self):
        pout = {"channels": [{"channel": "opacity", "value": "1.0", "axes": {"ParamMouthOpenY": [0, 1]}}]}
        client = MagicMock()
        client.call.return_value = (pout, [])
        result = steps.rig_pout_opacity(client, MESHES, ROWS, "Pout")
        self.assertEqual(result["status"], "skipped")
        self.assertIn("unsupported axes", result["error"])
        client.edit.assert_not_called()

    def test_rig_pout_preflights_before_binding(self):
        pout = info()
        client = MagicMock()
        client.call.return_value = (pout, [])
        with patch.object(steps, "bind_like") as bind:
            with self.assertRaisesRegex(ValueError, "opacity preflight"):
                steps.rig_pout(client, MESHES, ROWS)
        bind.assert_not_called()
        client.edit.assert_not_called()

    def test_partial_keyform_transaction_is_reported(self):
        client = MagicMock()
        client.edit.side_effect = [None, RuntimeError("PSD2Live refused edit")]
        result = steps._apply_keyforms_batched(client, [{"op": "set"}] * 129)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["applied"], 128)
        self.assertIn("refused", result["error"])

    def test_single_keyform_transaction_reports_failure_cleanly(self):
        client = MagicMock()
        client.call.side_effect = [
            ({"channels": []}, []),
            (info(), []),
            (info(), []),
        ]
        client.edit.side_effect = RuntimeError("PSD2Live refused edit")

        result = steps.rig_pout_opacity(client, MESHES, ROWS, "Pout")

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["applied"], 0)
        self.assertIn("PSD2Live refused edit", result["error"])
        client.edit.assert_called_once()
        self.assertEqual(client.edit.call_args.args[0], "keyform_apply")


if __name__ == "__main__":
    unittest.main()
