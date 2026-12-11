"""Read-only diagnosis of an opt-in pout yaw correction on the regular export."""
from itertools import product
import json
from pathlib import Path
import subprocess

import numpy as np
from PIL import Image

from kit_paths import find_node, find_vendor
from p2l_review import paged
from pout_geometry import measure, registered_mirror_iou
from studio_tags import POUT_SIZE, POUT_TOGGLE

X, Y, SIZE, SHOW = 'ParamAngleX', 'ParamAngleY', POUT_SIZE['id'], POUT_TOGGLE
UNPROVEN = 'vertex correspondence unproven; editable keyform topology unavailable'


class Unsuitable(ValueError):
    """The baseline does not qualify for this correction."""


def _check(condition, message):
    if not condition:
        raise Unsuitable(message)


def _probe(mesh, poses, export, work):
    node, core = find_node(), find_vendor()['core']
    _check(node and core, 'Missing Node or Cubism Core for validation')
    work.mkdir()
    req, out = work / 'request.json', work / 'poses.json'
    req.write_text(json.dumps({'mesh': mesh, 'poses': poses}), encoding='utf-8')
    proc = subprocess.run([node, str(Path(__file__).with_name('pout_probe.mjs')), str(core), str(export),
                           str(req), str(out)], timeout=90)
    _check(proc.returncode == 0, f'Core probe failed (exit {proc.returncode})')
    doc = json.loads(out.read_text(encoding='utf-8'))
    _check(len(doc['poses']) == len(poses), 'Incomplete Core pose sample')
    path = (export / doc['texture']).resolve()
    _check(export.resolve() in path.parents, 'Unexpected exported texture path')
    with Image.open(path) as image:
        _check('A' in image.getbands(), 'Atlas has no alpha channel')
        alpha = np.asarray(image.getchannel('A'))
    return doc, alpha


def _gate(neutral, left, right, pair_iou, size):
    _check(neutral['aspect'] < 1.4 and neutral['symmetry'] >= .92,
           f'Neutral contour unsuitable at size {size:g}')
    _check(np.isfinite(pair_iou) and pair_iou >= .92,
           f'Yaw endpoint registered mirror IoU {pair_iou:.3f} below .92 at size {size:g}')
    _check(left['angle'] < -10 and right['angle'] > 10 and min(left['aspect'], right['aspect']) > 1.18,
           f'Yaw endpoints do not show the paired wrong-side lean at size {size:g}')


def _outline_stats(m):
    return {'angle_deg': m['angle'], 'aspect': m['aspect'], 'self_mirror_iou': m['symmetry']}


def diagnose(c, mesh, export, work):
    """Measure only: this code never loads, saves or edits the live project.

    Matching indexed triangle sets does not prove source-to-export vertex
    identity (e.g. a symmetric mesh may admit automorphisms). The installed
    API exposes rest topology and summarized axis values/form counts, not a
    trustworthy export remap or the actual editable combination-key lattice.
    No candidate is created or adopted. A future probe should perturb and
    restore vertices in a disposable copy, export and verify an unambiguous
    affected Core index per native vertex, and compare the exact key cells
    and full axes/inherited/channel metadata before deciding whether to adopt.
    """
    report = {'status': 'skipped', 'reason': UNPROVEN, 'gate': 'unavailable', 'contours': []}
    try:
        info = c.call('workspace_inspect', {'target': 'mesh:' + mesh})[0]
        sizes = sorted(info.get('axes', {}).get(SIZE, []))
        _check(len(sizes) == 2 and sizes[0] < sizes[1], 'Missing or unsupported pout size keys')
        params = {p['id']: p for p in paged(c, 'parameters')}
        lo, mid, hi = (params[X][key] for key in ('min', 'default', 'max'))
        _check(lo < mid < hi and np.isclose(mid - lo, hi - mid, rtol=0, atol=1e-6),
               'Yaw endpoints are not symmetric about the default')
        pitch, shown = params[Y]['default'], params[SHOW]['max']
        xs = (lo, mid, hi)
        poses = [{X: x, Y: pitch, SIZE: sz, SHOW: shown} for sz, x in product(sizes, xs)]
        doc, alpha = _probe(mesh, poses, Path(export), Path(work))
        for i, size in enumerate(sizes):
            measured = []
            for sample in doc['poses'][3*i:3*i+3]:
                _check(abs(sample['opacity'] - 1) < .001, 'Pout is not fully visible in a sampled pose')
                measured.append(measure(sample['vertices'], doc['uv'], doc['triangles'], alpha, retain_mask=True))
            left, neutral, right = measured
            row = {'size': size, 'neutral': _outline_stats(neutral),
                   'left': {'yaw': lo, **_outline_stats(left)}, 'right': {'yaw': hi, **_outline_stats(right)}}
            report['contours'].append(row)
            pair_iou = registered_mirror_iou(left, right)
            row['endpoint_mirror_iou'] = pair_iou
            try:
                _gate(neutral, left, right, pair_iou, size)
            except Unsuitable as exc:
                row.update(gate='failed', detail=str(exc))
            else:
                row['gate'] = 'passed'
        report['gate'] = 'passed' if all(r['gate'] == 'passed' for r in report['contours']) else 'failed'
    except (ValueError, OSError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        report['diagnostic_error'] = str(exc)[:500]
    return report
