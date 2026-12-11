"""Put the VTube Studio model folder together from PSD2Live's export and the studio package.

- copies the export, without PSD2Live's own six sample expressions and its report;
- swaps in the atlases whose transparent edges were filled;
- writes the studio's expressions, converted to the model's parameters;
- writes one "show" expression per part the studio hides by default (props);
- sets the model name and the hotkeys in .vtube.json.

VTube Studio facts this file depends on (checked in VTube Studio 1.x, December 2026):
- "ScreenButton" must be 1..8 for an on-screen button or -1 for none. PSD2Live writes 0, which makes
  the hotkey list throw while the model loads.
- its own sample models put expressions on the number keys ("N1".."N8") and end with a
  "RemoveAllExpressions" hotkey. This file does the same: number keys 1..7, 8 clears.
"""
import hashlib
import json
import shutil
from pathlib import Path

from studio_expressions import _has_effect, convert

MOTION_NAMES = {"Idle": "待机", "Blink": "眨眼", "Nod": "点头", "Shake": "摇头", "Talk": "说话"}
CLEAR_KEY = 8


def _id(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _hotkey(name, action, file, number):
    """number 1..8 puts the hotkey on that number key and on-screen button; anything else leaves it without."""
    key, button = (f"N{number}", number) if 1 <= number <= 8 else ("", -1)
    return {"HotkeyID": _id(f"{action}:{name}:{file}"), "Name": name, "Action": action, "File": file, "Folder": "",
            "Triggers": {"Trigger1": key, "Trigger2": "", "Trigger3": "", "ScreenButton": button},
            "IsGlobal": False, "IsActive": True, "Minimized": False, "StopsOnLastFrame": False,
            "DeactivateAfterKeyTypedAfterMillis": -1}


def assemble(export: Path, package: Path, probe: list, fixed_atlases: dict, out: Path, model_name: str, shown_parts: list):
    """fixed_atlases: {texture path as model3 names it: replacement file}.
    shown_parts: [{"name": label, "parameter": id}] for parts hidden by default.
    Returns a summary dict. Refuses to write into an existing folder."""
    if out.exists():
        raise FileExistsError(f"refusing to overwrite {out}")
    model3_path = next(export.glob("*.model3.json"))
    stem = model3_path.name[: -len(".model3.json")]
    model3 = json.loads(model3_path.read_text(encoding="utf-8"))
    refs = model3["FileReferences"]
    old_expressions = {e["File"] for e in refs.get("Expressions", [])}

    out.mkdir(parents=True)
    for src in export.rglob("*"):
        rel = src.relative_to(export)
        if src.is_dir() or rel.name in old_expressions or rel.name.endswith(".report.json"):
            continue
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, out / rel)
    for texture in refs["Textures"]:
        if texture in fixed_atlases:
            shutil.copyfile(fixed_atlases[texture], out / texture)

    files, report = convert(package, probe)
    refs["Expressions"] = []
    for f in files:
        name = f"{stem}.studio_{f['id']}.exp3.json"
        (out / name).write_text(json.dumps(f["exp3"], ensure_ascii=False, indent=2), encoding="utf-8")
        refs["Expressions"].append({"Name": f["nameZh"], "File": name})
    studio_count = len(refs["Expressions"])

    probe_by_id = {row["id"]: row for row in probe}
    shown, not_shown = [], []
    for part in shown_parts:
        if not _has_effect(probe_by_id.get(part["parameter"])):
            not_shown.append({**part, "reason": "导出的模型里这个参数不存在或没有接图层"})
            continue
        name = f"{stem}.show_{part['parameter']}.exp3.json"
        exp3 = {"Type": "Live2D Expression", "FadeInTime": 0.15, "FadeOutTime": 0.15,
                "Parameters": [{"Id": part["parameter"], "Value": 1, "Blend": "Add"}]}
        (out / name).write_text(json.dumps(exp3, ensure_ascii=False, indent=2), encoding="utf-8")
        refs["Expressions"].append({"Name": f"显示{part['name']}", "File": name})
        shown.append(part)
    (out / model3_path.name).write_text(json.dumps(model3, ensure_ascii=False, indent=2), encoding="utf-8")

    vtube_path = next(out.glob("*.vtube.json"))
    vtube = json.loads(vtube_path.read_text(encoding="utf-8"))
    vtube["Name"] = model_name
    vtube["ModelID"] = _id(model_name)
    group_of = {m["File"]: group for group, items in refs.get("Motions", {}).items() for m in items}
    hotkeys = []
    for h in vtube.get("Hotkeys", []):
        if h["Action"] != "TriggerAnimation":
            continue  # PSD2Live's own expression hotkeys; their files are not copied
        h["Name"] = MOTION_NAMES.get(group_of.get(h["File"]), h["Name"])
        h["Triggers"]["ScreenButton"] = -1
        hotkeys.append(h)
    # key 8 clears, so at most seven expressions get a key and a button
    hotkeys += [_hotkey(e["Name"], "ToggleExpression", e["File"], n if n < CLEAR_KEY else 0)
                for n, e in enumerate(refs["Expressions"], 1)]
    hotkeys.append(_hotkey("清除表情", "RemoveAllExpressions", "", CLEAR_KEY))
    for h in hotkeys:
        if h["Triggers"].get("ScreenButton") == 0:
            h["Triggers"]["ScreenButton"] = -1
    vtube["Hotkeys"] = hotkeys
    vtube_path.write_text(json.dumps(vtube, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "folder": str(out), "files": len([p for p in out.rglob("*") if p.is_file()]),
        "studio_expressions": studio_count, "show_expressions": [p["name"] for p in shown], "show_skipped": not_shown,
        "hotkeys": [{"name": h["Name"], "key": h["Triggers"]["Trigger1"] or None} for h in hotkeys],
        "expression_report": report,
    }
