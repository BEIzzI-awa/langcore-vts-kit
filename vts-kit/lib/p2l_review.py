"""Shared helpers: paged inspection and pose comparison sheets."""
import json
from pathlib import Path

SHEETS = {
    "head_x": [{"ParamAngleX": v} for v in (-30, -15, 0, 15, 30)],
    "head_y": [{"ParamAngleY": v} for v in (-30, -15, 0, 15, 30)],
    "head_z_body": [{"ParamAngleZ": -30}, {"ParamAngleZ": 30}, {"ParamBodyAngleX": -10}, {"ParamBodyAngleX": 10},
                    {"ParamAngleX": 30, "ParamAngleY": 30}, {"ParamAngleX": -30, "ParamAngleY": -30}],
    "eyes": [{"ParamEyeLOpen": 1, "ParamEyeROpen": 1}, {"ParamEyeLOpen": 0.5, "ParamEyeROpen": 0.5},
             {"ParamEyeLOpen": 0, "ParamEyeROpen": 0}, {"ParamEyeLOpen": 0, "ParamEyeROpen": 1},
             {"ParamEyeBallX": -1}, {"ParamEyeBallX": 1}, {"ParamEyeBallY": -1}, {"ParamEyeBallY": 1}],
    "mouth": [{"ParamMouthOpenY": o, "ParamMouthForm": f} for o in (0, 0.5, 1) for f in (-1, 0, 1)],
    "brows": [{"ParamBrowLY": -1, "ParamBrowRY": -1}, {"ParamBrowLY": 1, "ParamBrowRY": 1},
              {"ParamBrowLAngle": -1, "ParamBrowRAngle": -1}, {"ParamBrowLAngle": 1, "ParamBrowRAngle": 1},
              {"ParamBrowLForm": -1, "ParamBrowRForm": -1}, {"ParamBrowLForm": 1, "ParamBrowRForm": 1}],
}
FACE = {"head_x", "head_y", "eyes", "mouth", "brows"}


def paged(c, scope):
    items, offset = [], 0
    while True:
        res = c.call("workspace_inspect", {"scope": scope, "offset": offset, "limit": 64})[0]
        got = res.get("items", [])
        items += got
        offset += len(got)
        if not got or offset >= res.get("total", offset):
            return items


def dump_layers(c, out: Path):
    layers = paged(c, "layers")
    (out / "layers.json").write_text(json.dumps(layers, ensure_ascii=False, indent=2), encoding="utf-8")
    for layer in layers:
        print("  ", layer["name"].ljust(24), str(layer.get("role")).ljust(12), str(layer.get("side")).ljust(6),
              str(layer.get("type")).ljust(7), layer.get("parameter") or "", ",".join(layer.get("tags") or []), flush=True)
    return layers


def render_sheets(c, out: Path, face_rect, names=None, extra=None):
    ov = c.call("workspace_overview", {"limit": 200})[0]
    cw, ch = ov["canvas"]
    known = {p["id"] for p in ov["parameters"]["items"]}
    sheets = dict(SHEETS)
    sheets.update(extra or {})
    for name, poses in sheets.items():
        if names and name not in names:
            continue
        poses = [{k: v for k, v in pose.items() if k in known} for pose in poses]
        if name in FACE or name in (extra or {}):
            left, top, width, height = face_rect
            viewport = {"mode": "canvas_rect", "left": left, "top": top, "width": width, "height": height}
        else:
            viewport = {"mode": "canvas_rect", "left": 0, "top": 0, "width": cw, "height": ch}
        try:
            _, images = c.call("view_render_poses", {
                "viewport": viewport, "poses": poses, "columns": min(3, len(poses)),
                "background": "checkerboard", "target_long_edge": 2000, "max_bytes": 12000000})
            for i, img in enumerate(images):
                (out / f"sheet_{name}{'' if i == 0 else '_' + str(i)}.png").write_bytes(img)
            print("sheet", name, "ok", flush=True)
        except Exception as exc:
            print("sheet", name, "->", exc, flush=True)
