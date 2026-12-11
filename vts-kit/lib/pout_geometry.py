"""Numerical probes for one identified, unmasked pout drawable (no project edits).

Caller verifies drawable/vertex identity, intended yaw convention and material
suitability. Failure to measure or invert a reliable local response is a skip,
not a reason to fall back to a mesh bounding box.
"""
import math
from itertools import combinations, permutations

import numpy as np


_SS = 4
_MAX_VERTICES = 8192
_MAX_TRIANGLES = 16384
_MAX_CELLS = 4_000_000         # one boolean subpixel mask
_MAX_WORK = 32_000_000         # cumulative triangle bounding-box samples


def _points(value, name):
    a = np.asarray(value)
    if a.ndim == 1 and a.size % 2 == 0:
        a = a.reshape(-1, 2)
    if (a.ndim != 2 or a.shape[1] != 2 or not 3 <= len(a) <= _MAX_VERTICES
            or a.dtype.kind not in 'ifu'):
        raise ValueError(f'{name}: expected finite indexed xy pairs within the vertex budget')
    a = a.astype(np.float64, copy=False)
    if not np.isfinite(a).all() or np.max(np.abs(a)) > 1e8:
        raise ValueError(f'{name}: invalid coordinate range')
    return a


def measure(vertices, uv, triangles, alpha, *, retain_mask=False):
    """Measure a binary silhouette at canvas-aligned quarter-pixel centers.

    vertices: canvas pixels (right/down); uv: Core normalized UVs (right/up).
    triangles: integer vertex triples; alpha: one 2-D uint8 atlas alpha plane.
    Barycentrically interpolate UVs then threshold the nearest texel at >70.
    Angle is an unoriented PCA axis in degrees, positive towards canvas +Y;
    aspect is major/minor standard deviation. Reflection IoU is registered on
    the visible centroid to the nearest subpixel column (no shape rescaling).
    """
    p = _points(vertices, 'vertices')
    uv = _points(uv, 'uv')
    if uv.shape != p.shape or np.any((uv < 0) | (uv > 1)):
        raise ValueError('uv: must match the mesh and be in [0, 1]')
    tex = np.asarray(alpha)
    if tex.ndim != 2 or tex.dtype != np.uint8 or min(tex.shape) < 1 or max(tex.shape) > 16384:
        raise ValueError('alpha: expected a nonempty uint8 atlas alpha plane up to 16384 per side')
    h, w = tex.shape
    idx = np.asarray(triangles)
    if idx.ndim == 1 and idx.size % 3 == 0:
        idx = idx.reshape(-1, 3)
    if (idx.ndim != 2 or idx.shape[1] != 3 or not 1 <= len(idx) <= _MAX_TRIANGLES
            or idx.dtype.kind not in 'ui' or idx.min() < 0 or idx.max() >= len(p)):
        raise ValueError('triangles: invalid indices or triangle budget exceeded')

    origin = np.floor(p.min(axis=0) * _SS).astype(np.int64)
    q = p * _SS - origin               # triangle coordinates in subpixel-cell units
    width, height = map(int, np.ceil(q.max(axis=0)))
    if min(width, height) < 1 or width * height > _MAX_CELLS or max(width, height) > 16384:
        raise ValueError('silhouette raster is empty or exceeds the measurement budget')
    mask = np.zeros((height, width), dtype=bool)
    source_texels = set()  # capped witness of source detail, independent of canvas magnification
    work = 0
    for tri in idx:
        a, b, c = q[tri]
        e, f = b - a, c - a
        det = e[0] * f[1] - e[1] * f[0]
        if abs(det) < 1e-10:
            raise ValueError('collapsed posed triangle')
        x0, y0 = np.floor(np.minimum(np.minimum(a, b), c)).astype(int)
        x1, y1 = np.ceil(np.maximum(np.maximum(a, b), c)).astype(int)
        work += int(x1 - x0) * int(y1 - y0)
        if work > _MAX_WORK:
            raise ValueError('triangle raster work budget exceeded')
        # Strip the rasterization so a single large triangle cannot allocate
        # full-mask-sized barycentric, UV and index arrays simultaneously.
        xs = np.arange(x0, x1) + (0.5 - a[0])
        uv0, uv1, uv2 = uv[tri]
        strip = max(1, 65536 // max(1, x1 - x0))
        for row in range(y0, y1, strip):
            stop = min(row + strip, y1)
            ys = np.arange(row, stop)[:, None] + (0.5 - a[1])
            s = (xs * f[1] - ys * f[0]) / det
            t = (ys * e[0] - xs * e[1]) / det
            inside = (s >= -1e-12) & (t >= -1e-12) & (s + t <= 1 + 1e-12)
            u = uv0[0] + s * (uv1[0] - uv0[0]) + t * (uv2[0] - uv0[0])
            v = uv0[1] + s * (uv1[1] - uv0[1]) + t * (uv2[1] - uv0[1])
            ix = np.clip(np.floor(u * w).astype(np.intp), 0, w - 1)
            iy = np.clip(np.floor((1 - v) * h).astype(np.intp), 0, h - 1)
            visible = inside & (tex[iy, ix] > 70)
            mask[row:stop, x0:x1] |= visible
            if len(source_texels) < 16:
                source_texels.update(np.unique(iy[visible] * w + ix[visible])[:16])

    cols, rows = mask.sum(axis=0), mask.sum(axis=1)
    count = int(rows.sum())
    # Supersampling refines edge locations; it does not make a one-pixel
    # feature a reliable direction estimate. Demand real canvas footprint.
    if (len(source_texels) < 16 or count < 16 * _SS**2 or np.count_nonzero(cols) < 4 * _SS
            or np.count_nonzero(rows) < 4 * _SS):
        raise ValueError('too little visible alpha to measure')
    x, y = np.arange(width, dtype=float), np.arange(height, dtype=float)
    cx, cy = (x @ cols) / count, (y @ rows) / count
    center = (origin + [cx + .5, cy + .5]) / _SS
    x -= cx
    y -= cy
    # Bound temporaries even on systems where boolean-to-double matmul copies.
    xy = sum(y[i:i+64] @ (mask[i:i+64] @ x) for i in range(0, height, 64))
    cov = np.array([[(x*x) @ cols, xy], [xy, (y*y) @ rows]]) / (count * _SS**2)
    minor, major = np.linalg.eigvalsh(cov)
    if minor <= 1e-9:
        raise ValueError('singular silhouette covariance')
    angle = math.degrees(.5 * math.atan2(2 * cov[0, 1], cov[0, 0] - cov[1, 1]))
    # Column i reflects to k-i. Count the full union including pixels whose
    # reflection lies outside the cropped mask, without allocating a canvas.
    k = int(round(2 * cx))
    lo, hi = max(0, k - width + 1), min(width, k + 1)
    overlap = mask[:, lo:hi]
    inter = np.count_nonzero(overlap & overlap[:, ::-1])
    result = {'center': center, 'cov': cov, 'aspect': math.sqrt(major/minor),
              'angle': angle, 'symmetry': inter / (2 * count - inter)}
    if retain_mask:
        result['mask'] = mask
        result['subpixel_centroid'] = (cx, cy)
    return result


def registered_mirror_iou(left, right):
    """Reflect the right mask and register to the left centroid by translation only."""
    try:
        a, b = left['mask'], right['mask'][:, ::-1]
        ax, ay = left['subpixel_centroid']
        bx, by = right['subpixel_centroid']
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('endpoint mirror IoU unavailable: missing measured masks') from exc
    dx, dy = round(ax - (b.shape[1] - 1 - bx)), round(ay - by)
    x0, x1 = max(0, dx), min(a.shape[1], b.shape[1] + dx)
    y0, y1 = max(0, dy), min(a.shape[0], b.shape[0] + dy)
    inter = 0
    if x0 < x1 and y0 < y1:
        inter = np.count_nonzero(a[y0:y1, x0:x1] & b[y0-dy:y1-dy, x0-dx:x1-dx])
    union = np.count_nonzero(a) + np.count_nonzero(b) - inter
    if not union:
        raise ValueError('endpoint mirror IoU unavailable: empty silhouette pair')
    return inter / union


def vertex_deltas(rest, active_scale, posed, measurement, *, full_pose):
    """Return MCP ``translate.delta`` pairs in active-keyform bounds.

    ``rest`` is the full-size native mesh. ``full_pose`` and ``posed`` are
    verified like-indexed canvas coordinates at the same yaw/pitch and at full
    and active size respectively. ``active_scale`` is the measured active/full
    ratio of *local* bounds, not the canvas-axis extent under a skewed parent.
    The full-size map absorbs orientation. Invert it in native units, then
    divide by the active bounds because MCP multiplies by those on write.
    """
    r, p, full = (_points(rest, 'rest'), _points(posed, 'posed'), _points(full_pose, 'full_pose'))
    scale = np.asarray(active_scale, dtype=float)
    if (r.shape != p.shape or r.shape != full.shape or scale.shape != (2,)
            or not np.isfinite(scale).all() or np.any(scale <= 0)):
        raise ValueError('missing vertex correspondence or invalid active size scale')
    full_bounds = np.ptp(r, axis=0)
    active_bounds = full_bounds * scale
    if not np.isfinite(active_bounds).all() or min(np.min(full_bounds), np.min(active_bounds)) < 1e-6:
        raise ValueError('degenerate active keyform bounds')
    center, cov = np.asarray(measurement['center']), np.asarray(measurement['cov'])
    if (center.shape != (2,) or cov.shape != (2, 2) or not np.isfinite(center).all()
            or not np.isfinite(cov).all() or not np.allclose(cov, cov.T)
            or np.linalg.eigvalsh(cov)[0] <= 1e-9):
        raise ValueError('invalid silhouette moments')
    # Fit once in full-size bounds. Changing the active size never changes the
    # calibration of B; it changes the conversion to MCP edit units below.
    local = (r - r.mean(axis=0)) / full_bounds
    full_centered = full - full.mean(axis=0)
    b, _, rank, _ = np.linalg.lstsq(local, full_centered, rcond=None)
    if rank != 2 or np.linalg.cond(local) > 1e4 or np.linalg.cond(b) > 1e4:
        raise ValueError('ill-conditioned pose-local map')
    for coords, predicted in ((full_centered, local @ b), (p - p.mean(axis=0), (local * scale) @ b)):
        residual = np.linalg.norm(predicted - coords, axis=1)
        if residual.max() > .05 * np.linalg.svd(coords, compute_uv=False)[-1] / math.sqrt(len(p)):
            raise ValueError('parent deformation is not locally affine enough to invert safely')
    # A unit-determinant shear flips cov_xy and preserves the visible centroid.
    shift = np.zeros_like(p)
    shift[:, 0] = (-2 * cov[0, 1] / cov[1, 1]) * (p[:, 1] - center[1])
    full_normalized_delta = np.linalg.solve(b.T, shift.T).T
    return full_normalized_delta * (full_bounds / active_bounds)


def _assignment(cost):
    """Minimum-cost square assignment in O(n^3), without a SciPy dependency."""
    n = len(cost)
    u, v = np.zeros(n + 1), np.zeros(n + 1)
    p, way = np.zeros(n + 1, dtype=int), np.zeros(n + 1, dtype=int)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = np.full(n + 1, np.inf)
        used = np.zeros(n + 1, dtype=bool)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta, j1 = np.inf, 0
            for j in range(1, n + 1):
                if used[j]:
                    continue
                cur = cost[i0 - 1, j - 1] - u[i0] - v[j]
                if cur < minv[j]:
                    minv[j], way[j] = cur, j0
                if minv[j] < delta:
                    delta, j1 = minv[j], j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    result = np.full(n, -1, dtype=int)
    for j in range(1, n + 1):
        result[p[j] - 1] = j - 1
    if len(set(result.tolist())) != n:
        raise ValueError('invalid vertex assignment')
    return result


def _refine_affine(rest, core, initial):
    """Alternating affine fit and assignment; every source triple hypothesis is tried."""
    mapping = np.asarray(initial, dtype=int)
    homogeneous = np.c_[rest, np.ones(len(rest))]
    for _ in range(6):
        transform = np.linalg.lstsq(homogeneous, core[mapping], rcond=None)[0]
        predicted = homogeneous @ transform
        cost = np.linalg.norm(predicted[:, None, :] - core[None, :, :], axis=2) ** 2
        updated = _assignment(cost)
        if np.array_equal(updated, mapping):
            break
        mapping = updated
    transform = np.linalg.lstsq(homogeneous, core[mapping], rcond=None)[0]
    residual = np.linalg.norm(homogeneous @ transform - core[mapping], axis=1)
    return mapping, transform, residual


def identity_correspondence(rest, core):
    """Prove like-indexed rest/Core vertices, or return supported=False.

    A single equal vertex count or triangle list is not evidence. All affine
    hypotheses generated from a maximally non-collinear native triple are
    assigned globally. Only a low-error identity permutation with a clearly
    worse runner-up is accepted. The small vertex budget keeps exhaustive
    three-point hypothesis generation bounded; larger meshes safely skip.
    """
    r, c = _points(rest, 'rest'), _points(core, 'core')
    if r.shape != c.shape or not 3 <= len(r) <= 12:
        raise ValueError('identity correspondence needs matching 3–12 vertex arrays')
    n = len(r)
    homogeneous = np.c_[r, np.ones(n)]
    anchors = max(combinations(range(n), 3), key=lambda tri: abs(np.linalg.det(homogeneous[list(tri)])))
    if abs(np.linalg.det(homogeneous[list(anchors)])) < 1e-10:
        raise ValueError('degenerate native mesh coordinates')
    source = homogeneous[list(anchors)]
    candidates = {}
    for target in permutations(range(n), 3):
        transform = np.linalg.solve(source, c[list(target)])
        if not np.isfinite(transform).all() or np.linalg.cond(transform[:2]) > 1e4:
            continue
        predicted = homogeneous @ transform
        cost = np.linalg.norm(predicted[:, None, :] - c[None, :, :], axis=2) ** 2
        mapping, transform, residual = _refine_affine(r, c, _assignment(cost))
        key = tuple(mapping.tolist())
        score = float(np.max(residual))
        if key not in candidates or score < candidates[key][0]:
            candidates[key] = (score, float(np.sqrt(np.mean(residual ** 2))), transform)
    if not candidates:
        raise ValueError('no finite rest-to-Core affine correspondence')
    rows = sorted((score, rms, key, transform) for key, (score, rms, transform) in candidates.items())
    best, runner = rows[0], rows[1]
    score, rms, mapping, transform = best
    result = {'mapping': list(mapping), 'max_residual_px': score, 'rms_residual_px': rms,
              'runner_up_mapping': list(runner[2]), 'runner_up_max_residual_px': runner[0],
              'transform': transform.tolist(), 'anchors': list(anchors),
              'candidate_permutations': len(rows)}
    if mapping != tuple(range(n)):
        result.update(supported=False, reason='exported vertex order is not identity; automatic remapping is disabled')
    elif score > .05:
        result.update(supported=False, reason=f'rest-to-Core affine residual {score:.4f}px exceeds .05px')
    elif runner[0] < max(.5, 10 * score):
        result.update(supported=False, reason='vertex correspondence is ambiguous under the native affine symmetry')
    else:
        result.update(supported=True, reason='unique low-residual identity correspondence')
    return result
