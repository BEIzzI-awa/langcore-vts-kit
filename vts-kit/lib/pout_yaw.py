"""Opt-in pout yaw correction, proved and evaluated in a disposable session.

No exported vertex order is assumed. Neutral rest/Core correspondence and an
indexed calibration deformation must both agree before correction. Candidate
edits are adopted only after a second Cubism Core export/readback passes.
"""
from itertools import product
import json
import math
from pathlib import Path
import subprocess

import numpy as np
from PIL import Image

from kit_paths import find_node, find_vendor
from p2l_review import paged
from p2l_session import session
from p2l_steps import export_vts
from pout_geometry import identity_correspondence, measure, registered_mirror_iou, vertex_deltas
from studio_tags import POUT_SIZE, POUT_SMALL, POUT_TOGGLE

X, Y, SIZE, SHOW = 'ParamAngleX', 'ParamAngleY', POUT_SIZE['id'], POUT_TOGGLE


class Unsuitable(ValueError):
    """The baseline or candidate does not qualify for safe adoption."""


def _check(condition, message):
    if not condition:
        raise Unsuitable(message)


def _inspect(c, target):
    return c.call('workspace_inspect', {'target': target})[0]


def _topology(c, target):
    result = []
    for section, count in [('vertices', 'vertex_count'), ('triangles', 'triangle_count')]:
        page = c.call('mesh_get_topology', {'target': target, 'section': section, 'limit': 4096})[0]
        rows = page['items']
        _check(page['coordinate_space'] == 'mesh_rest' and len(rows) == page[count]
               and all(row[0] == i for i, row in enumerate(rows)), 'Incomplete indexed mesh topology')
        result.append(np.asarray([row[1:] for row in rows]))
    _check(3 <= len(result[0]) <= 12, 'Indexed correction needs 3–12 vertices per keyform')
    return result


def _axis_values(c, info, params, axis):
    p = params[axis]
    values = {p['min'], p['default'], p['max']}
    for ancestor in info.get('inherited', []):
        if axis in ancestor.get('parameters', []):
            values.update(_inspect(c, ancestor['target'])['axes'][axis])
    limit = 9 if axis == X else 5
    _check(len(values) <= limit and p['min'] < p['default'] < p['max'], f'Unsupported {axis} grid')
    return sorted(values)


def _midpoints(keys):
    return sorted(set(keys) | {(a + b) / 2 for a, b in zip(keys, keys[1:])})


def _probe(c, mesh, poses, folder):
    """Export the current disposable session and read exact Core vertices."""
    export_vts(c, folder)
    node, core = find_node(), find_vendor()['core']
    _check(node and core, 'Missing Node or Cubism Core for validation')
    doc = None
    for start in range(0, len(poses), 512):
        req, out = folder / f'request-{start}.json', folder / f'poses-{start}.json'
        batch = poses[start:start + 512]
        req.write_text(json.dumps({'mesh': mesh, 'poses': batch}), encoding='utf-8')
        proc = subprocess.run([node, str(Path(__file__).with_name('pout_probe.mjs')), str(core), str(folder),
                               str(req), str(out)], capture_output=True, timeout=90)
        if proc.returncode:
            raise ValueError('Core probe failed: ' + proc.stderr.decode('utf-8', 'replace')[-500:])
        page = json.loads(out.read_text(encoding='utf-8'))
        _check(len(page['poses']) == len(batch), 'Incomplete Core pose sample')
        if doc is None:
            doc = page
        else:
            _check(doc['invariants'] == page['invariants'], 'Export changed during probe')
            doc['poses'].extend(page['poses'])
    path = (folder / doc['texture']).resolve()
    _check(folder.resolve() in path.parents, 'Unexpected exported texture path')
    with Image.open(path) as image:
        _check('A' in image.getbands(), 'Atlas has no alpha channel')
        alpha = np.asarray(image.getchannel('A'))
    return doc, alpha


def _canonical(triangles):
    return sorted(tuple(sorted(int(v) for v in row)) for row in triangles)


def _measure(doc, alpha, poses, shown, mask_keys=()):
    result = {}
    for pose, sample in zip(poses, doc['poses']):
        if pose[SHOW] == shown:
            _check(abs(sample['opacity'] - 1) < .001, 'Pout is not fully visible in a sampled pose')
            key = (pose[X], pose[Y], pose[SIZE])
            result[key] = measure(sample['vertices'], doc['uv'], doc['triangles'], alpha,
                                  retain_mask=key in mask_keys)
    return result


def _correctable(m, yaw):
    return yaw * m['angle'] > 0 and m['aspect'] >= 1.05


def _gate(measured, xs, y0, x0, sizes):
    for size in sizes:
        neutral = measured[x0, y0, size]
        _check(neutral['aspect'] < 1.4 and neutral['symmetry'] >= .92,
               f'Neutral contour unsuitable (size {size:g}, aspect {neutral["aspect"]:.3f}, '
               f'mirror IoU {neutral["symmetry"]:.3f})')
        left, right = measured[xs[0], y0, size], measured[xs[-1], y0, size]
        pair_iou = registered_mirror_iou(left, right)
        _check(np.isfinite(pair_iou) and pair_iou >= .92,
               f'Yaw endpoint registered mirror IoU {pair_iou:.3f} below .92 at size {size:g}')
        for x, m in ((xs[0], left), (xs[-1], right)):
            _check(abs(m['angle']) > 10 and m['aspect'] > 1.18 and _correctable(m, x - x0),
                   f'Yaw endpoints do not show the paired wrong-side lean at size {size:g}')


def _same_export(before, after):
    for field in ('uv', 'triangles', 'texture', 'invariants'):
        _check(before[field] == after[field], f'Exported {field} changed')


def _calibrate(c, source, mesh, rest, triangles, before, pose, root, stats):
    """Prove each native index by a temporary signature edit, then reopen baseline."""
    correspondence = identity_correspondence(rest, before['poses'][0]['vertices'])
    stats['correspondence'] = correspondence
    _check(correspondence['supported'], correspondence['reason'])
    n = len(rest)
    signatures = np.array([[.010 * (i + 1), .006 * ((i % 3) - 1)] for i in range(n)], dtype=float)
    operations = [{'type': 'translate', 'delta': signatures[i].tolist(), 'selection': {'indices': [i]}}
                  for i in range(n)]
    key = {SHOW: pose[SHOW], SIZE: pose[SIZE]}
    result = c.edit('rig_deform', changes=[{'target': 'mesh:' + mesh, 'key': key, 'operations': operations}])
    diagnostics = result.get('geometry_diagnostics', {})
    _check(diagnostics.get('safe') is True and not diagnostics.get('violations'),
           'Indexed calibration deformation was not geometrically safe')
    calibrated, _ = _probe(c, mesh, [pose], root / 'calibration')
    _same_export(before, calibrated)
    observed = np.asarray(calibrated['poses'][0]['vertices']) - np.asarray(before['poses'][0]['vertices'])
    # At full size MCP deltas are fractions of the native rest bounds. The
    # independently fitted neutral affine map predicts each Core displacement.
    transform = np.asarray(correspondence['transform'])[:2]
    predicted = (signatures * np.ptp(rest, axis=0)) @ transform
    signal = np.linalg.norm(predicted, axis=1)
    residual = np.linalg.norm(observed - predicted, axis=1)
    stats['calibration'] = {'max_residual_px': float(np.max(residual)),
                            'min_predicted_displacement_px': float(np.min(signal)),
                            'observed_displacements': observed.tolist(),
                            'predicted_displacements': predicted.tolist()}
    _check(np.min(signal) >= .05, 'Mesh is too small for an unambiguous indexed calibration signal')
    _check(np.max(residual) <= .02,
           f'Indexed calibration residual {np.max(residual):.4f}px exceeds .02px')
    # Never carry the calibration deformation into the actual candidate.
    c.edit('project_open', path=str(source), discard_unsaved=True)
    reopened_rest, reopened_triangles = _topology(c, 'mesh:' + mesh)
    _check(np.array_equal(reopened_rest, rest) and np.array_equal(reopened_triangles, triangles),
           'Reopening the disposable baseline changed mesh identity or topology')


def _verify(before, after, original, candidate, poses, x0, shown, stats, authored, untouched=()):
    _same_export(before, after)
    indices = np.asarray(before['triangles'])
    worst_angle = worst_key_angle = worst_interpolated_angle = worst_center = 0.0
    direction_checks = 0
    for pose, old, new in zip(poses, before['poses'], after['poses']):
        _check(abs(old['opacity'] - new['opacity']) <= 1e-6, 'Sampled pout opacity changed')
        v, w = np.asarray(old['vertices']), np.asarray(new['vertices'])
        _check(v.shape == w.shape, 'Vertex count changed')

        def areas(points):
            a, b, c = points[indices].transpose(1, 0, 2)
            return ((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1])
                    - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0]))

        old_area, new_area = areas(v), areas(w)
        _check(np.all(old_area * new_area > 0) and np.all(np.abs(new_area) >= .2 * np.abs(old_area)),
               'Triangle flipped or collapsed')
        key = (pose[X], pose[Y], pose[SIZE])
        if pose[X] == x0 or key in untouched:
            _check(np.max(np.abs(v - w)) <= .02, 'Geometry changed at a protected keyform')
        if pose[SHOW] != shown:
            continue
        m, n = original[key], candidate[key]
        yaw = pose[X] - x0
        center = float(np.linalg.norm(n['center'] - m['center']))
        worst_center = max(center, worst_center)
        if m['aspect'] >= 1.05:
            _check(n['aspect'] >= 1.04, 'Corrected contour lost its principal direction')
            wanted = -m['angle'] if _correctable(m, yaw) else m['angle']
            angle = float(abs((n['angle'] - wanted + 90) % 180 - 90))
            worst_angle = max(worst_angle, angle)
            if key in authored:
                # Authored shapes should closely match the reflected silhouette.
                worst_key_angle = max(worst_key_angle, angle)
            else:
                # Between keys, the requirement is direction correction, not an
                # exact nonlinear PCA-angle mirror. Preserve this deviation as
                # evidence instead of hiding it or rejecting a correct turn.
                worst_interpolated_angle = max(worst_interpolated_angle, angle)
                if _correctable(m, yaw):
                    direction_checks += 1
                    _check(yaw * n['angle'] < 0, 'Interpolated pout retains wrong-side lean')
                _check(not (n['aspect'] >= 1.18 and yaw * n['angle'] > 10),
                       'Interpolated pout developed a strong wrong-side lean')
    stats.update(samples_checked=len(poses), max_angle_error_deg=worst_angle,
                 max_key_angle_error_deg=worst_key_angle,
                 max_interpolated_angle_error_deg=worst_interpolated_angle,
                 interpolated_direction_checks=direction_checks, max_center_shift_px=worst_center)
    _check(worst_key_angle <= 2, 'Authored keyform failed 2-degree mirror-angle validation')
    _check(worst_center <= .5, 'Candidate failed center validation')


def _stage(c, source, mesh, root, stats):
    target = 'mesh:' + mesh
    info = _inspect(c, target)
    axes = info.get('axes', {})
    _check(SIZE in axes and set(axes) <= {SHOW, SIZE}, 'Pout has missing size or existing custom geometry axes')
    rest, triangles = _topology(c, target)
    params = {p['id']: p for p in paged(c, 'parameters')}
    xs, ys = [_axis_values(c, info, params, a) for a in (X, Y)]
    stats.update(inherited_yaw_keys=len(xs), authored_yaw_keys=len(xs))
    x0, y0 = params[X]['default'], params[Y]['default']
    sizes = sorted(axes[SIZE])
    full = params[SIZE]['default']
    _check(len(sizes) == 2 and sizes[0] == params[SIZE]['min'] == 0 and full == sizes[-1],
           'Expected zero/full pout size keys')
    shown, hidden = params[SHOW]['max'], params[SHOW]['min']
    toggles = sorted(axes.get(SHOW, [shown]))
    _check(set(toggles) <= {shown, hidden}, 'Unsupported pout toggle key grid')
    samples = list(product(_midpoints(xs), _midpoints(ys), _midpoints(sizes), [shown, hidden, (shown + hidden) / 2]))
    # A 9×5 inherited grid with midpoints, two sizes and three visibility
    # states is 1,377 poses. Midpoints check direction and geometric safety.
    _check(len(samples) <= 1600, 'Combined pose sample exceeds supported budget')
    poses = [dict(zip((X, Y, SIZE, SHOW), key)) for key in samples]
    calibration_pose = {X: x0, Y: y0, SIZE: full, SHOW: shown}
    poses = [calibration_pose] + [pose for pose in poses if pose != calibration_pose]
    before, alpha = _probe(c, mesh, poses, root / 'baseline')
    _check(len(rest) == len(before['uv']) and _canonical(triangles) == _canonical(before['triangles']),
           'MCP and Core mesh vertex/triangle indices differ')
    mask_keys = {(x, y0, size) for x in (xs[0], xs[-1]) for size in sizes}
    original = _measure(before, alpha, poses, shown, mask_keys)
    _gate(original, xs, y0, x0, sizes)
    _calibrate(c, source, mesh, rest, triangles, before, calibration_pose, root, stats)

    vertices = {(pose[X], pose[Y], pose[SIZE], pose[SHOW]): np.asarray(sample['vertices'])
                for pose, sample in zip(poses, before['poses'])}
    output = []
    for x, y, size in product(xs, ys, sizes):
        m = original[x, y, size]
        if not _correctable(m, x - x0):
            continue
        # rig_pout authors exactly these local size factors. vertex_deltas also
        # checks the measured full/active affine fit and rejects a mismatch.
        scale = np.asarray(POUT_SMALL if size == sizes[0] else [1., 1.])
        posed = vertices[x, y, size, shown]
        full_pose = vertices[x, y, full, shown]
        delta = vertex_deltas(rest, scale, posed, m, full_pose=full_pose)
        for toggle in toggles:
            key = {X: x, Y: y, SIZE: size}
            if SHOW in axes:
                key[SHOW] = toggle
                _check(np.allclose(vertices[x, y, size, toggle], posed, rtol=0, atol=.02),
                       'Toggle changes baseline pout geometry')
            operations = [{'type': 'translate', 'delta': d.tolist(), 'selection': {'indices': [i]}}
                          for i, d in enumerate(delta)]
            output.append({'target': target, 'key': key, 'operations': operations})
    _check(output, 'No eligible yaw keyforms')

    # Seed the exact editable lattice first, then verify it before any correction.
    seeds = []
    for x, y, size, toggle in product(xs, ys, sizes, toggles):
        key = {X: x, Y: y, SIZE: size}
        if SHOW in axes:
            key[SHOW] = toggle
        seeds.append({'op': 'seed', 'target': target, 'key': key})
    for start in range(0, len(seeds), 12):
        c.edit('keyform_apply', changes=seeds[start:start + 12])
    expected_axes = {X: xs, Y: ys, SIZE: sizes}
    if SHOW in axes:
        expected_axes[SHOW] = toggles
    seeded_info = _inspect(c, target)
    _check(set(seeded_info.get('axes', {})) == set(expected_axes), 'Seeded geometry axes are incomplete')
    for name, values in expected_axes.items():
        _check(np.allclose(seeded_info['axes'][name], values, rtol=0, atol=1e-6),
               f'Seeded {name} keyform lattice differs')
    expected_forms = math.prod(len(values) for values in expected_axes.values())
    _check(seeded_info.get('forms') == expected_forms, 'Editable keyform count does not match the seeded lattice')
    stats['seeded_keyforms'] = len(seeds)

    for start in range(0, len(output), 8):
        result = c.edit('rig_deform', changes=output[start:start + 8])
        diagnostics = result.get('geometry_diagnostics', {})
        _check(diagnostics.get('safe') is True and not diagnostics.get('violations'),
               'PSD2Live reported unsafe yaw geometry')
    stats['edited_keyforms'] = len(output)
    staged_info = _inspect(c, target)
    _check(all(info.get(k) == staged_info.get(k) for k in ('parent', 'static', 'channels', 'part', 'visible')),
           'Mesh parent, appearance or channel bindings changed')
    after, alpha2 = _probe(c, mesh, poses, root / 'candidate')
    measured = _measure(after, alpha2, poses, shown, mask_keys)
    changed = {(change['key'][X], change['key'][Y], change['key'][SIZE]) for change in output}
    untouched = set(product(xs, ys, sizes)) - changed
    authored = set(product(xs, ys, sizes))
    _verify(before, after, original, measured, poses, x0, shown, stats, authored, untouched)


def correct(c, mesh, work, tool):
    """Edit only an independent session; adopt solely after Core readback passes."""
    root = Path(work).resolve() / 'pout-yaw'
    original, candidate = root / 'baseline.psd2live', root / 'candidate.psd2live'
    stats = {}
    try:
        root.mkdir(parents=True)
        c.call('project_save_as', {'state': c.state(), 'path': str(original)})
        with session(root / 'session', tool) as stage:
            stage.edit('project_open', path=str(original), discard_unsaved=True)
            _stage(stage, original, mesh, root, stats)
            stage.call('project_save_as', {'state': stage.state(), 'path': str(candidate)})
    except Exception as exc:
        return {**stats, 'status': 'rejected' if stats.get('edited_keyforms') else 'skipped',
                'reason': str(exc)[:500]}
    try:
        c.call('project_open', {'state': c.state(), 'path': str(candidate), 'discard_unsaved': True})
    except Exception as exc:
        # A lost acknowledgment is ambiguous. Abort if baseline cannot be restored.
        c.call('project_open', {'state': c.state(), 'path': str(original), 'discard_unsaved': True})
        return {**stats, 'status': 'rejected', 'reason': f'Candidate adoption failed: {exc}'[:500]}
    return {**stats, 'status': 'applied'}
