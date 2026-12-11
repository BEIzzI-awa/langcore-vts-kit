"""Convert the studio's expression files to the parameters of the PSD2Live-built model.

The studio exports each expression as offsets from its neutral pose (Blend "Add") in the studio's
own parameter ids. The model PSD2Live builds has a different parameter set, so each studio
parameter is carried over, re-targeted, or dropped with a reason.

    convert(package_dir, probe) -> (files, report)

`package_dir` is the studio's export: reference/expressions.json (or expressions.json),
expressions/*.exp3.json and parameters.json. `probe` is the output of param_probe.mjs for the
model: ranges, defaults and whether a parameter moves or fades anything at all.

Mouth rules follow the studio renderer (webglRenderer.ts):
- its pout layer replaces the open mouth when pucker or funnel is high and the mouth is open;
- otherwise pucker and funnel only make the mouth narrower.
"""
import json
from pathlib import Path

from studio_tags import POUT_SIZE, POUT_SMALL, POUT_TOGGLE

NO_COUNTERPART = {
    "ParamEyeLSmile": "模型没有笑眼参数（下眼睑上抬）",
    "ParamEyeRSmile": "模型没有笑眼参数（下眼睑上抬）",
    "ParamCatEarGlow": "耳朵灯效是工作室的着色器效果，没有对应图层",
    "ParamCheek": "脸红是工作室画出来的效果，PSD 里没有脸红图层",
    "ParamCheekPuff": "鼓腮是工作室对脸部网格的变形，模型里没有这个变形",
}
MOUTH = ("ParamMouthOpenY", "ParamMouthForm", "ParamMouthX", "ParamMouthFunnel", "ParamMouthPucker")
NARROW = "ParamMouthPuckerWiden"


def _clamp(v, low=0.0, high=1.0):
    return max(low, min(high, v))


def _has_effect(row):
    return row is not None and any(row[k]["moved"] or row[k]["faded"] for k in ("atMin", "atMax"))


def _mouth(values, model_has_pout):
    """Studio mouth values (absolute) -> list of (model id, value, blend) and notes."""
    get = lambda key: values.get(key, 0.0)  # noqa: E731
    open_y, funnel, pucker = get("ParamMouthOpenY"), get("ParamMouthFunnel"), get("ParamMouthPucker")
    pout_blend = _clamp(max((pucker - 0.30) * 2.2, (funnel - 0.42) * 2.1))
    open_alpha = _clamp((open_y - 0.06) * 6.5)
    wants_pout = pout_blend * open_alpha >= 0.5
    if wants_pout and model_has_pout:
        width = 0.72 + funnel * 0.40 - pucker * 0.20  # studio's pout scale along x
        size = _clamp((width - POUT_SMALL[0]) / (1 - POUT_SMALL[0]))
        out = [(POUT_TOGGLE, 1.0, "Add"), (POUT_SIZE["id"], round(size - 1, 4), "Add"), (NARROW, -1.0, "Add"),
               ("ParamMouthOpenY", 0.0, "Multiply"), ("ParamMouthForm", 0.0, "Multiply"), ("ParamMouthX", 0.0, "Multiply")]
        note = ("嘟嘴图层代替张开的嘴：嘴的开合、嘴角、左右偏移在这个表情开着时被锁住"
                f"（工作室里嘟嘴宽度 {width:.2f}，换成嘟嘴大小 {size:.2f}）")
        return out, [{"id": "mouth", "kind": "retargeted", "detail": note}]
    narrow = _clamp((funnel * 0.32 + pucker * 0.38) / 0.43)
    out = [("ParamMouthOpenY", open_y, None), ("ParamMouthForm", get("ParamMouthForm"), None),
           ("ParamMouthX", get("ParamMouthX"), None)]
    notes = []
    if wants_pout:
        notes.append({"id": "mouth", "kind": "dropped", "detail": "工作室里这个表情用嘟嘴图层，模型里没有可用的嘟嘴图层，改成收窄的普通嘴"})
    if narrow > 0.01:
        out.append((NARROW, round(-narrow, 4), "Add"))
        if not wants_pout:
            notes.append({"id": "mouth", "kind": "retargeted",
                          "detail": f"圆唇 {funnel:.2f}、嘟嘴 {pucker:.2f} 没到出嘟嘴图层的程度，换成收窄嘴型 {narrow:.2f}"})
    return out, notes


def convert_one(expression, studio_defaults, probe_by_id):
    """Returns (exp3 dict or None, notes). notes: list of {id, kind, detail}."""
    values = dict(studio_defaults)
    touched = set()
    for entry in expression.get("Parameters", []):
        values[entry["Id"]] = studio_defaults.get(entry["Id"], 0.0) + float(entry["Value"])
        touched.add(entry["Id"])

    model_has_pout = _has_effect(probe_by_id.get(POUT_TOGGLE)) and POUT_SIZE["id"] in probe_by_id
    wanted, notes = [], []  # (model id, value, blend); blend None = absolute studio value, becomes an Add offset
    for sid in sorted(touched - set(MOUTH)):
        if sid in NO_COUNTERPART and not _has_effect(probe_by_id.get(sid)):
            notes.append({"id": sid, "kind": "dropped", "detail": NO_COUNTERPART[sid]})
        else:
            wanted.append((sid, values[sid], None))
    if touched & set(MOUTH):
        mouth, mouth_notes = _mouth(values, model_has_pout)
        wanted += mouth
        notes += mouth_notes

    params = []
    for mid, value, blend in wanted:
        row = probe_by_id.get(mid)
        if row is None:
            notes.append({"id": mid, "kind": "dropped", "detail": f"模型没有 {mid}"})
            continue
        if not _has_effect(row):
            notes.append({"id": mid, "kind": "dropped", "detail": f"模型里 {mid} 没有接任何图层"})
            continue
        if blend is None:  # absolute studio value -> offset from the studio's neutral, clamped to the model's range
            want = value - studio_defaults.get(mid, row["def"])
            got = _clamp(want, row["min"] - row["def"], row["max"] - row["def"])
            if abs(got - want) > 1e-6:
                notes.append({"id": mid, "kind": "clamped",
                              "detail": f"{mid} 范围 {row['min']:g}..{row['max']:g}，偏移 {want:+.2f} 截成 {got:+.2f}"})
            value, blend = round(got, 4), "Add"
        if blend == "Add" and value == 0:
            continue
        params.append({"Id": mid, "Value": value, "Blend": blend})
    if not params:
        return None, notes
    return {"Type": "Live2D Expression", "FadeInTime": expression.get("FadeInTime", 0.25),
            "FadeOutTime": expression.get("FadeOutTime", 0.25), "Parameters": params}, notes


def read_listing(package_dir: Path):
    """The studio's expression list: [{id, name, nameZh, file}], or [] when the package has none."""
    for rel in ("reference/expressions.json", "expressions.json"):
        path = package_dir / rel
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8")).get("expressions", [])
    return [{"id": f.name[: -len(".exp3.json")], "name": f.name[: -len(".exp3.json")], "nameZh": f.name[: -len(".exp3.json")],
             "file": f"expressions/{f.name}"} for f in sorted((package_dir / "expressions").glob("*.exp3.json"))]


def convert(package_dir: Path, probe: list):
    probe_by_id = {row["id"]: row for row in probe}
    params_file = package_dir / "parameters.json"
    studio_defaults = ({p["id"]: p["default"] for p in json.loads(params_file.read_text(encoding="utf-8"))["parameters"]}
                       if params_file.is_file() else {})
    files, report = [], []
    for item in read_listing(package_dir):
        source = json.loads((package_dir / item["file"]).read_text(encoding="utf-8"))
        exp3, notes = convert_one(source, studio_defaults, probe_by_id)
        report.append({"id": item["id"], "nameZh": item.get("nameZh") or item["id"], "name": item.get("name") or item["id"],
                       "parameters": [] if exp3 is None else exp3["Parameters"], "notes": notes})
        if exp3 is not None:
            files.append({**item, "nameZh": item.get("nameZh") or item["id"], "exp3": exp3})
    return files, report
