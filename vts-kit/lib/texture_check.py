"""Live2D 贴图/部件边缘检查（可选修复）。

检查项（每个 PNG）：
  ring0_nonzero_pct  透明区紧贴可见像素(alpha>=1)那一圈的 RGB 非零比例。PSD2Live 导出会把透明边缘 RGB 清零，
                     这个值低 = 转头/缩放时会出黑边。目标 >= 95%。
  dark_fringe_px     半透明边缘(alpha 1..239)里明显比内部暗的像素（毛边/黑晕）。目标 0 或很少。
  islands            alpha>=10 的连通块数；主体之外的小碎块 = 切件残渣。
  stray_px           除最大连通块外、面积 < --island-min 的碎块像素数。

用法：
  python texture_check.py <png 或 目录> [...] [--atlas] [--json out.json] [--fix OUT_DIR] [--bleed 8]
  部件 PNG 用默认模式；导出的图集 texture_00.png 加 --atlas。
  --fix   只往 alpha==0 的像素里外扩 RGB（不改任何可见像素），写到 OUT_DIR，绝不覆盖原文件。
输出：每个文件一行摘要 + 最后一行 PASS/FAIL 总数。只读摘要即可，不要再去翻 PNG。
"""
import argparse, json, sys
from pathlib import Path
import numpy as np
from PIL import Image

NB8 = [(-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
       (-1, -1, .7), (-1, 1, .7), (1, -1, .7), (1, 1, .7)]


def shift(a, dy, dx, fill=0):
    out = np.full_like(a, fill)
    h, w = a.shape[:2]
    out[max(0, dy):h + min(0, dy), max(0, dx):w + min(0, dx)] = \
        a[max(0, -dy):h + min(0, -dy), max(0, -dx):w + min(0, -dx)]
    return out


def dilate(m, r=1):
    for _ in range(r):
        m = m | shift(m, 1, 0, False) | shift(m, -1, 0, False) | shift(m, 0, 1, False) | shift(m, 0, -1, False)
    return m


def components(mask):
    """4 连通标记，返回各块面积（降序）。纯 numpy 并查集式迭代，部件图尺寸下够快。"""
    try:
        from scipy import ndimage
        lab, n = ndimage.label(mask)
        sizes = np.bincount(lab.ravel())[1:]
        return sorted(sizes.tolist(), reverse=True)
    except ImportError:
        pass
    h, w = mask.shape
    lab = np.zeros((h, w), np.int32)
    sizes, cur = [], 0
    ys, xs = np.nonzero(mask)
    for y0, x0 in zip(ys, xs):
        if lab[y0, x0]:
            continue
        cur += 1
        stack, cnt = [(y0, x0)], 0
        lab[y0, x0] = cur
        while stack:
            y, x = stack.pop(); cnt += 1
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not lab[ny, nx]:
                    lab[ny, nx] = cur; stack.append((ny, nx))
        sizes.append(cnt)
    return sorted(sizes, reverse=True)


def bleed(arr, steps):
    """只往 alpha==0 像素外扩 RGB；可见像素(alpha>=1)一个都不改。"""
    a = arr[:, :, 3]
    out = arr[:, :, :3].astype(np.float32)
    valid = a >= 40
    for _ in range(steps):
        need = (~valid) & (a == 0)
        if not need.any():
            break
        acc = np.zeros_like(out); cnt = np.zeros(a.shape, np.float32)
        for dy, dx, wt in NB8:
            mv = shift(valid, dy, dx, False).astype(np.float32) * wt
            acc += shift(out, dy, dx) * mv[:, :, None]; cnt += mv
        grow = need & (cnt > 0)
        out[grow] = acc[grow] / cnt[grow][:, None]
        valid = valid | grow
    res = arr.copy()
    res[:, :, :3] = np.where((a == 0)[:, :, None], out, arr[:, :, :3]).round().clip(0, 255).astype(np.uint8)
    return res


def check(path, island_min, atlas=False):
    arr = np.asarray(Image.open(path).convert("RGBA"))
    a = arr[:, :, 3]; rgb = arr[:, :, :3].astype(np.int32)
    opaque = a >= 240
    if not (a > 0).any():
        return {"file": str(path), "empty": True, "pass": False}, arr
    # 透明像素里紧贴任意可见像素(alpha>=1)的一圈：GPU 双线性采样会混到它们的 RGB
    ring = dilate(a >= 1, 1) & (a == 0)
    nz = int((rgb[ring].sum(1) > 0).sum()) if ring.any() else 0
    ring_pct = round(100 * nz / max(1, int(ring.sum())), 1)
    # 半透明边缘亮度 vs 附近不透明内部亮度
    semi = (a >= 1) & (a < 240)
    lum = rgb.mean(2)
    # 局部比较：半透明像素 vs 周围 5x5 内不透明像素的平均亮度（避免把本来就深色的部件算成黑边）
    s = np.zeros(a.shape, np.float32); c = np.zeros(a.shape, np.float32)
    ol = np.where(opaque, lum, 0).astype(np.float32); of = opaque.astype(np.float32)
    for dy in range(-2, 3):
        for dx in range(-2, 3):
            s += shift(ol, dy, dx); c += shift(of, dy, dx)
    local = np.where(c > 0, s / np.maximum(c, 1), 0)
    dark = int((semi & (a >= 30) & (c > 0) & (local > 40) & (lum < local * 0.5)).sum())
    if atlas:  # 图集里本来就是很多块，只看黑边指标
        r = {"file": str(path), "size": list(a.shape[::-1]), "ring0_nonzero_pct": ring_pct, "dark_fringe_px": dark}
        r["pass"] = ring_pct >= 95
        return r, arr
    sizes = components(a >= 10)
    stray = int(sum(s for s in sizes[1:] if s < island_min))
    r = {"file": str(path), "size": list(a.shape[::-1]), "ring0_nonzero_pct": ring_pct,
         "dark_fringe_px": dark, "islands": len(sizes), "stray_px": stray}
    r["pass"] = ring_pct >= 95 and dark <= 50 and stray == 0
    return r, arr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--json")
    ap.add_argument("--fix")
    ap.add_argument("--bleed", type=int, default=8, help="外扩像素数，需 <= 导出 texturePadding")
    ap.add_argument("--atlas", action="store_true", help="导出的 texture_XX.png：只判 ring0")
    ap.add_argument("--island-min", type=int, default=200)
    o = ap.parse_args()
    files = []
    for p in map(Path, o.paths):
        files += sorted(p.rglob("*.png")) if p.is_dir() else [p]
    results, fails = [], 0
    for f in files:
        r, arr = check(f, o.island_min, o.atlas)
        if o.fix and not r.get("empty"):
            dst = Path(o.fix) / f.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.resolve() == f.resolve():
                sys.exit("拒绝覆盖原文件：--fix 必须指向新目录")
            Image.fromarray(bleed(arr, o.bleed)).save(dst)
            r2, _ = check(dst, o.island_min, o.atlas)
            r["after_fix_ring0_nonzero_pct"] = r2["ring0_nonzero_pct"]
        fails += not r["pass"]
        results.append(r)
        flag = "PASS" if r["pass"] else "FAIL"
        print(f"{flag} {f.name}: ring0={r.get('ring0_nonzero_pct')}% dark={r.get('dark_fringe_px')} "
              f"islands={r.get('islands')} stray={r.get('stray_px')}"
              + (f" -> fixed ring0={r['after_fix_ring0_nonzero_pct']}%" if "after_fix_ring0_nonzero_pct" in r else ""))
    print(f"TOTAL {len(results)} files, PASS {len(results) - fails}, FAIL {fails}")
    if o.json:
        Path(o.json).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
