"""One command: the studio's export package -> a model folder VTube Studio can load.

    python vts-kit/convert.py                    converts the package this kit sits in
    python vts-kit/convert.py <package folder>   converts another unzipped export
      --name NAME      model name shown in VTube Studio (default: <psd name>-vts)
      --install        also copy the finished folder into VTube Studio's Live2DModels
      --no-sheets      skip the expression check images (they need a browser)

Every run writes into a new folder, <package>/vts-build/run-NN/, and never changes the package:
    convert.log        everything this script printed
    tags.json          how each layer was classified, and which ones were guessed
    model.psd2live     the PSD2Live project, for opening in PSD2Live by hand
    sheet_*.png        pose sheets rendered by PSD2Live (head turn, eyes, mouth, pout, props)
    export/            PSD2Live's raw export
    <name>/            the finished model folder
    expressions/       every expression rendered from the finished files
    report.json        each step with pass / fail / skipped, and what a person still has to look at
    转换报告.md         the same, to read

Exit code: 0 all automatic checks passed, 1 a step or check failed, 2 something required is missing
(run setup.py). Passing the automatic checks is not the same as looking right: see 转换报告.md.
"""
import argparse
import collections
import json
import os
import shutil
import subprocess
import sys
import traceback
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
LIB = HERE / "lib"
sys.path.insert(0, str(LIB))
import kit_paths  # noqa: E402

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# setup.py makes a Python environment of its own when this one lacks the packages: use it
_venv = kit_paths.venv_python()
if _venv and Path(sys.executable).resolve() != _venv.resolve() and not os.environ.get("VTS_KIT_IN_VENV"):
    sys.exit(subprocess.call([str(_venv), str(Path(__file__).resolve()), *sys.argv[1:]],
                             env={**os.environ, "VTS_KIT_IN_VENV": "1"}))

RING0_MIN = 95.0        # % of the transparent ring next to visible pixels that carries colour
OPACITY_TOLERANCE = 0.01
DRIFT_PER_UNIT = 3.0    # canvas pixels a toggled layer may slide off its anchor, per studio rig unit
MOVING = ("ParamAngleX", "ParamEyeLOpen", "ParamMouthOpenY")

_log_file = None


def log(*parts):
    text = " ".join(str(p) for p in parts)
    print(text, flush=True)
    if _log_file:
        _log_file.write(text + "\n")
        _log_file.flush()


def _json_tail(text):
    """The JSON document at the end of a tool's output (the Cubism Core prints a version line first)."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.strip() in ("{", "["):
            try:
                return json.loads("\n".join(lines[i:]))
            except ValueError:
                continue
    raise ValueError("no JSON in output:\n" + text[-800:])


def _run(command, **kwargs):
    done = subprocess.run([str(c) for c in command], capture_output=True, text=True, encoding="utf-8", errors="replace", **kwargs)
    return done.returncode, done.stdout, done.stderr


def prerequisites():
    missing = []
    if os.name != "nt":
        missing.append("Windows（这套工具只能在 Windows 上跑）")
    if kit_paths.find_psd2live() is None:
        missing.append("PSD2Live " + kit_paths.PSD2LIVE_VERSION)
    if kit_paths.find_node() is None:
        missing.append("Node.js")
    if kit_paths.find_vendor()["core"] is None:
        missing.append("Live2D Cubism Core")
    modules = kit_paths.python_modules()
    missing += [f"Python 包 {name}" for name in ("PIL", "numpy") if not modules[name]]
    return missing


def rects(parts_json):
    """Canvas rectangles [left, top, width, height] for the check images, from the studio's anchors."""
    cw, ch = parts_json["canvas"]["width"], parts_json["canvas"]["height"]
    anchors = parts_json.get("anchors") or {}
    if not all(k in anchors for k in ("eyeLCenter", "eyeRCenter", "mouthCenter")):
        return {"face": [cw * 0.2, 0, cw * 0.6, ch * 0.42], "mouth": [cw * 0.36, ch * 0.2, cw * 0.28, ch * 0.12],
                "head": [cw * 0.3, ch * 0.03, cw * 0.4, ch * 0.3]}
    (lx, ly), (rx, ry), (mx, my) = anchors["eyeLCenter"], anchors["eyeRCenter"], anchors["mouthCenter"]
    d, cx, ey = abs(lx - rx), (lx + rx) / 2, (ly + ry) / 2

    def clamp(left, top, width, height):
        left, top = max(0, left), max(0, top)
        return [left, top, min(width, cw - left), min(height, ch - top)]

    return {"face": clamp(cx - 2.7 * d, ey - 2.9 * d, 5.4 * d, 5.0 * d),
            "mouth": clamp(mx - 1.25 * d, my - 0.9 * d, 2.5 * d, 1.5 * d),
            "head": clamp(cx - 1.8 * d, ey - 2.5 * d, 3.6 * d, 3.6 * d)}


def build(package, parts_json, psd, run, tool, pout_yaw=False):
    """The PSD2Live session. Returns what happened; raises when PSD2Live refuses a step."""
    from p2l_session import session
    from p2l_review import paged, render_sheets
    import p2l_steps as steps
    import studio_tags as st

    r = rects(parts_json)
    with session(run / "work", tool) as c:
        c.call("project_import_psd", {"state": c.state(), "path": str(psd), "discard_unsaved": True,
                                      "modifiers": "recommended"})
        rows = steps.tag_and_generate(c, parts_json)
        (run / "tags.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        guessed = [row for row in rows if row["how"] != "rule"]
        log(f"   图层 {len(rows)} 个，按规则归类 {len(rows) - len(guessed)} 个，靠猜 {len(guessed)} 个")
        for row in guessed:
            log(f"      猜：{row['layer']} -> {'+'.join(row['tags'])}（{row['how'][7:]}）")

        before, after = steps.bake(c)
        log(f"   修改器栈 {before} 项，烘焙后剩 {after} 项")
        done, refused = steps.plain_ids(c)
        (run / "renames.json").write_text(json.dumps({"done": done, "refused": refused}, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"   改成普通 ID {len(done)} 个，被拒 {len(refused)} 个")

        meshes = steps.meshes_by_layer(c)
        pout = steps.rig_pout(c, meshes, rows)
        if pout:
            log("   嘟嘴图层：", json.dumps(pout, ensure_ascii=False))
        if pout and pout_yaw and pout.get('size_axis'):
            from pout_yaw import correct
            pout['yaw'] = correct(c, meshes[st.POUT_LAYER], run / 'work', tool)
            log("   嘟嘴转向临时会话验证：", json.dumps(pout['yaw'], ensure_ascii=False))
        c.call("project_save_as", {"state": c.state(), "path": str(run / "model.psd2live")})

        ov = c.call("workspace_overview", {"limit": 200})[0]
        counts = {k: ov[k]["total"] for k in ("parameters", "deformers", "physics")}
        log(f"   参数 {counts['parameters']} 个，变形器 {counts['deformers']} 个，物理组 {counts['physics']} 个")

        render_sheets(c, run, r["face"], names={"head_x", "head_y", "eyes", "mouth", "brows"})
        render_sheets(c, run, r["face"], names={"head_z_body"})
        if pout:
            size, toggle = st.POUT_SIZE["id"], st.POUT_TOGGLE
            render_sheets(c, run, r["mouth"], names={"pout"}, extra={"pout": [
                {}, {"ParamMouthX": 1}, {toggle: 1}, {toggle: 1, size: 0}, {size: 0},
                {toggle: 1, "ParamMouthPuckerWiden": -1}, {toggle: 1, size: 0, "ParamMouthPuckerWiden": -1},
                {toggle: 1, "ParamMouthOpenY": 0.12, "ParamMouthPuckerWiden": -1},
                {toggle: 1, size: 0, "ParamMouthOpenY": 0.12, "ParamMouthPuckerWiden": -1}]})
            render_sheets(c, run, r["head"], names={"pout_turn"}, extra={"pout_turn": [
                {toggle: 1, "ParamAngleX": -45}, {toggle: 1, "ParamAngleX": 45}, {toggle: 1, "ParamAngleY": -30},
                {toggle: 1, "ParamAngleY": 30}, {toggle: 1, "ParamAngleX": 30, "ParamAngleY": 30}, {toggle: 1, "ParamAngleZ": 30}]})
        cw, ch = ov["canvas"]
        hidden = [row for row in rows if row["variant"] and row["variant"][1].startswith("ParamShow")]
        if hidden:
            poses = [{}] + [{row["variant"][1]: 1} for row in hidden] + [{row["variant"][1]: 1, "ParamAngleX": 30} for row in hidden]
            for n in range(0, len(poses), 9):
                name = f"props_{n // 9 + 1}"
                render_sheets(c, run, [0, 0, cw, ch], names={name}, extra={name: poses[n:n + 9]})

        losses = steps.export_vts(c, run / "export")
        log(f"   导出完成，导出报告里的损失 {len(losses)} 条：",
            dict(collections.Counter(f"{x['feature']}/{x['handling']}" for x in losses)))
        layer_names = {layer["name"] for layer in paged(c, "layers")}
    part_ids = {p["id"] for p in parts_json.get("parts", [])}
    return {"rows": rows, "guessed": guessed, "refused": refused, "meshes": meshes, "pout": pout, "counts": counts,
            "losses": losses, "missing_layers": sorted(part_ids - layer_names), "extra_layers": sorted(layer_names - part_ids)}


def clean_work(run):
    """PSD2Live unpacks about 400 MB of plugins into its home folder on every start. Keep only crash logs."""
    work = run / "work"
    if not work.is_dir():
        return
    for crash in work.rglob("hs_err_pid*.log"):
        shutil.copyfile(crash, run / crash.name)
    shutil.rmtree(work, ignore_errors=True)


def main():
    global _log_file
    ap = argparse.ArgumentParser(description="工作室导出包 -> VTube Studio 模型文件夹")
    ap.add_argument("package", nargs="?", default=str(HERE.parent))
    ap.add_argument("--name")
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--no-sheets", action="store_true")
    ap.add_argument("--pout-yaw", action="store_true",
                    help="在独立临时会话中校准、修正并读回验证适合的嘟嘴转向；不安全则跳过")
    args = ap.parse_args()

    package = Path(args.package).resolve()
    if not (package / "parts.json").is_file():
        sys.exit(f"{package} 里没有 parts.json：这不是工作室导出的包（先把导出的 zip 解压）")
    parts_json = json.loads((package / "parts.json").read_text(encoding="utf-8"))
    psd = package / parts_json["psd"]
    if not psd.is_file():
        sys.exit(f"找不到 PSD：{psd}")
    missing = prerequisites()
    if missing:
        print("缺少：" + "、".join(missing) + "\n先运行：python vts-kit/setup.py（只检查），确认后 python vts-kit/setup.py --install")
        sys.exit(2)

    name = args.name or f"{psd.stem}-vts"
    builds = package / "vts-build"
    number = 1
    while (builds / f"run-{number:02d}").exists():
        number += 1
    run = builds / f"run-{number:02d}"
    run.mkdir(parents=True)
    _log_file = open(run / "convert.log", "w", encoding="utf-8")
    python, node = sys.executable, kit_paths.find_node()
    vendor = kit_paths.find_vendor()
    steps_done = []

    def step(step_id, title, status, detail):
        steps_done.append({"id": step_id, "title": title, "status": status, "detail": detail})
        log(f"[{ {'pass': '通过', 'fail': '失败', 'skipped': '跳过', 'warn': '注意'}[status] }] {title}：{detail}")

    log(f"包：{package}\n输出：{run}\n模型名：{name}")
    deliverable = run / name
    built = None
    try:
        # 1 PSD2Live ---------------------------------------------------------------------------
        log("\n1/6 PSD2Live：导入 PSD、打标签、生成绑定、导出")
        try:
            built = build(package, parts_json, psd, run, kit_paths.find_psd2live(), pout_yaw=args.pout_yaw)
        finally:
            clean_work(run)
        problems = []
        if built["refused"]:
            problems.append(f"{len(built['refused'])} 个对象改不成普通 ID")
        if built["missing_layers"]:
            problems.append("PSD 里缺这些部件的图层：" + "、".join(built["missing_layers"]))
        if built["pout"] and not built["pout"].get("size_axis"):
            problems.append("嘟嘴大小参数没加上：" + str(built["pout"].get("size_axis_error")))
        step("build", "PSD2Live 建模和导出", "fail" if problems else "pass",
             "；".join(problems) or f"参数 {built['counts']['parameters']}，变形器 {built['counts']['deformers']}，物理组 {built['counts']['physics']}")
        if built["pout"]:
            gate = built["pout"].get("opacity_gate") or {"status": "skipped", "error": "opacity gate did not run"}
            gate_status = {"applied": "pass", "failed": "fail", "partial": "fail", "skipped": "warn"}.get(
                gate.get("status"), "fail")
            step("pout-opacity", "嘟嘴与普通嘴显隐互斥", gate_status,
                 json.dumps(gate, ensure_ascii=False))
        if args.pout_yaw:
            yaw = (built['pout'] or {}).get('yaw', {'status': 'skipped', 'reason': 'Missing pout, anchor or size axis'})
            yaw_status = {'applied': 'pass', 'rejected': 'warn', 'skipped': 'skipped'}.get(yaw.get('status'), 'fail')
            step('pout-yaw', '嘟嘴转头修正（独立会话校准与读回）', yaw_status, json.dumps(yaw, ensure_ascii=False))
        if built["guessed"]:
            step("tags", "图层归类", "warn", f"{len(built['guessed'])} 个图层的 ID 不在规则里，是按分组和位置猜的："
                 + "、".join(f"{row['layer']}→{'+'.join(row['tags'])}" for row in built["guessed"])
                 + "。看 sheet_head_x.png 和 sheet_props_*.png 确认它们跟对了地方")
        if built["losses"]:
            step("export-losses", "导出报告", "warn", "；".join(sorted({f"{x['feature']}: {x['handling']}" for x in built["losses"]})))

        export = run / "export"
        model3 = json.loads(next(export.glob("*.model3.json")).read_text(encoding="utf-8"))
        textures = model3["FileReferences"]["Textures"]

        # 2 atlas edges ------------------------------------------------------------------------
        log("\n2/6 图集：给透明边缘补颜色（不补的话转头时露黑边）")
        if len({Path(t).name for t in textures}) != len(textures):
            raise RuntimeError(f"图集文件重名，没法分别修：{textures}")
        fixed_dir = run / "atlas-fixed"
        code, out, err = _run([python, LIB / "texture_check.py", *[export / t for t in textures], "--atlas",
                               "--fix", fixed_dir, "--bleed", "3", "--json", run / "atlas.json"])
        log("   " + out.strip().replace("\n", "\n   "))
        if code != 0:
            raise RuntimeError("texture_check 出错：" + err[-600:])
        atlas_rows = json.loads((run / "atlas.json").read_text(encoding="utf-8"))
        fixed, worst = {}, 100.0
        for texture, row in zip(textures, atlas_rows):
            before, after = row.get("ring0_nonzero_pct", 0), row.get("after_fix_ring0_nonzero_pct", 0)
            if after >= before:
                fixed[texture] = fixed_dir / Path(texture).name
            worst = min(worst, max(before, after))
        step("atlas", "图集边缘", "pass" if worst >= RING0_MIN else "fail",
             f"{len(textures)} 张图集，补色后最低 {worst}%（要求 ≥ {RING0_MIN:g}%）")

        # 3 what the exported model really has ---------------------------------------------------
        log("\n3/6 读导出的 moc3：每个参数的范围和实际效果")
        code, out, err = _run([node, LIB / "param_probe.mjs", vendor["core"], export, run / "param_probe.json"])
        if code != 0 or not (run / "param_probe.json").is_file():
            raise RuntimeError("param_probe 出错：" + (err or out)[-600:])
        probe = json.loads((run / "param_probe.json").read_text(encoding="utf-8"))
        dead = [row["id"] for row in probe if not (row["atMin"]["moved"] or row["atMin"]["faded"] or row["atMax"]["moved"] or row["atMax"]["faded"])]
        log(f"   参数 {len(probe)} 个，其中 {len(dead)} 个不带动任何图层")

        # 4 the model folder ---------------------------------------------------------------------
        log("\n4/6 组装模型文件夹：表情、热键、模型名")
        from assemble import assemble
        by_id = {p["id"]: p for p in parts_json.get("parts", [])}
        shown_parts = [{"name": (by_id.get(row["layer"]) or {}).get("nameZh") or row["layer"], "parameter": row["variant"][1]}
                       for row in built["rows"] if row["variant"] and row["variant"][1].startswith("ParamShow")]
        summary = assemble(export, package, probe, fixed, deliverable, name, shown_parts)
        (run / "expressions-report.json").write_text(json.dumps(summary["expression_report"], ensure_ascii=False, indent=1), encoding="utf-8")
        by_reason = collections.defaultdict(list)
        for e in summary["expression_report"]:
            for n in e["notes"]:
                if n["kind"] == "dropped" and e["nameZh"] not in by_reason[n["detail"]]:
                    by_reason[n["detail"]].append(e["nameZh"])
        dropped = [f"{reason}（{'、'.join(names)}）" for reason, names in by_reason.items()]
        empty = [e["nameZh"] for e in summary["expression_report"] if not e["parameters"]]
        step("assemble", "组装", "pass", f"{summary['files']} 个文件，工作室表情 {summary['studio_expressions']} 个，"
             f"道具显示开关 {len(summary['show_expressions'])} 个；热键 " + "、".join(f"{h['key'][1:] if h['key'] else '无键'}={h['name']}" for h in summary["hotkeys"]))
        if dropped or empty or summary["show_skipped"]:
            step("expressions", "表情换算", "warn", "；".join(
                ([f"整个表情没换出来：{'、'.join(empty)}"] if empty else [])
                + ([f"道具开关没生成：{'、'.join(p['name'] for p in summary['show_skipped'])}"] if summary["show_skipped"] else [])
                + dropped))

        # 5 checks on the finished folder --------------------------------------------------------
        log("\n5/6 检查成品文件夹")
        code, out, err = _run([node, LIB / "core_check.mjs", vendor["core"], deliverable])
        core = _json_tail(out) if out.strip() else {"ok": False, "error": err[-400:]}
        (run / "core-check.json").write_text(json.dumps(core, ensure_ascii=False, indent=1), encoding="utf-8")
        problems = []
        if not core.get("ok"):
            problems.append("Cubism Core 打不开这个 moc3：" + str(core.get("error")))
        else:
            for key, label in (("missingFiles", "缺文件"), ("physicsIdsNotInModel", "物理引用了不存在的参数"),
                               ("groupIdsNotInModel", "眨眼/口型分组引用了不存在的参数")):
                if core.get(key):
                    problems.append(f"{label}：{core[key]}")
            if core.get("expressionIdsNotInModel"):
                problems.append(f"表情引用了不存在的参数：{core['expressionIdsNotInModel']}")
            if (core.get("vtube") or {}).get("unmappedOutputs"):
                problems.append(f"面捕映射指向不存在的参数：{core['vtube']['unmappedOutputs']}")
            still = [pid for pid in MOVING if not isinstance(core["drawablesMovedByParameter"].get(pid), int)
                     or core["drawablesMovedByParameter"][pid] == 0]
            if still:
                problems.append("这些参数动了但画面不变：" + "、".join(still))
        step("core", "Cubism Core 载入检查", "fail" if problems else "pass", "；".join(problems)
             or f"参数 {core['parameters']}，图层 {core['drawables']}，物理组 {core['physicsGroups']}，面捕映射 {len(core['vtube']['mapped'])} 条")

        import studio_tags as st
        checks = []
        for row in built["rows"]:
            if not row["variant"]:
                continue
            mesh = built["meshes"].get(row["layer"])
            anchor = built["meshes"].get(st.POUT_ANCHOR_LAYER) if row["layer"] == st.POUT_LAYER else None
            checks.append({"layer": row["layer"], "mesh": mesh, "toggle": row["variant"][1], "anchor": anchor})
        if checks:
            (run / "toggle-checks.json").write_text(json.dumps(checks, ensure_ascii=False, indent=1), encoding="utf-8")
            code, out, err = _run([node, LIB / "toggle_check.mjs", vendor["core"], deliverable, run / "toggle-checks.json"])
            results = _json_tail(out) if out.strip() else []
            (run / "toggle-results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
            limit = DRIFT_PER_UNIT * float(parts_json.get("scale") or 1)
            problems = [] if results else ["toggle_check 没有输出：" + err[-300:]]
            for res in results:
                if res.get("error"):
                    problems.append(f"{res['layer']}：{res['error']}")
                    continue
                worst = res["worstOpacityError"]
                if worst["err"] > OPACITY_TOLERANCE:
                    problems.append(f"{res['layer']} 的显隐被别的参数带动（{worst.get('at')} 时不透明度 {worst.get('opacity')}，应为 {worst.get('toggle')}）")
                if res.get("maxDriftFromAnchorInCanvasPixels", 0) > limit:
                    problems.append(f"{res['layer']} 转头时偏离嘴 {res['maxDriftFromAnchorInCanvasPixels']} 像素（上限 {limit:g}）")
            step("toggles", "开关图层检查", "fail" if problems else "pass", "；".join(problems)
                 or f"{len(results)} 个开关图层，每个 {results[0]['posesChecked']} 个姿势，显隐只跟自己的参数走"
                 + "".join(f"；{res['layer']} 转头最大偏移 {res['maxDriftFromAnchorInCanvasPixels']} 像素" for res in results if "maxDriftFromAnchorInCanvasPixels" in res))

        # 6 expression images ----------------------------------------------------------------------
        log("\n6/6 表情检查图：用成品文件渲染每个表情")
        modules = kit_paths.python_modules()
        if args.no_sheets:
            step("sheets", "表情检查图", "skipped", "按 --no-sheets 跳过")
        elif not modules["playwright"] or not all(vendor.values()):
            step("sheets", "表情检查图", "skipped", "缺 playwright 或 PixiJS（python vts-kit/setup.py --install 会装）。没有这些图，表情只能进 VTube Studio 里逐个按键看")
        else:
            r = rects(parts_json)["face"]
            cw, ch = parts_json["canvas"]["width"], parts_json["canvas"]["height"]
            face = f"{r[0] / cw:.4f},{r[1] / ch:.4f},{(r[0] + r[2]) / cw:.4f},{(r[1] + r[3]) / ch:.4f}"
            code, out, err = _run([python, LIB / "expression_sheet.py", kit_paths.vendor_dir(), deliverable, run / "expressions", face])
            images = sorted((run / "expressions").glob("expressions_*.png")) if (run / "expressions").is_dir() else []
            if code == 0 and images:
                step("sheets", "表情检查图", "pass", f"{len(images)} 张，在 {run / 'expressions'}")
            elif code == 3:
                step("sheets", "表情检查图", "skipped", "启动不了浏览器：" + out.strip()[-300:])
            else:
                step("sheets", "表情检查图", "fail", (err or out).strip()[-500:])
    except Exception as exc:
        log(traceback.format_exc())
        step("crash", "转换中断", "fail", f"{type(exc).__name__}: {str(exc)[:600]}")

    failed = [s for s in steps_done if s["status"] == "fail"]
    installed = None
    if args.install and not failed and deliverable.is_dir():
        models = kit_paths.find_vts_models()
        if models is None:
            step("install", "放进 VTube Studio", "skipped", "没找到 VTube Studio 的 Live2DModels 文件夹，请手动复制成品文件夹")
        elif (models / name).exists():
            step("install", "放进 VTube Studio", "skipped", f"{models / name} 已经存在，没有覆盖。换个名字：--name 新名字")
        else:
            shutil.copytree(deliverable, models / name)
            installed = str(models / name)
            step("install", "放进 VTube Studio", "pass", installed)

    sheets = sorted(p.name for p in run.glob("sheet_*.png"))
    look = [
        f"PSD2Live 姿势图（{run}）：" + "、".join(sheets) if sheets else "PSD2Live 姿势图没生成",
        f"表情检查图（{run / 'expressions'}）：每个表情 × 静止 / 说话中 / 转头",
        "进 VTube Studio 实机看：摄像头面捕、口型同步、数字键 1–7 的表情和 8 清除、5 个动作热键。无头渲染通过不代表这些通过",
    ]
    report = {"package": str(package), "run": str(run), "model_name": name,
              "deliverable": str(deliverable) if deliverable.is_dir() else None, "installed_to": installed,
              "result": "failed" if failed else "automatic checks passed", "steps": steps_done, "look_at": look}
    (run / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    mark = {"pass": "通过", "fail": "**失败**", "skipped": "跳过", "warn": "注意"}
    lines = [f"# 转换报告：{name}", "", f"- 结果：{'有步骤失败，成品不能用' if failed else '自动检查全部通过（还需要人看图和实机确认，见最后一节）'}",
             f"- 成品文件夹：{report['deliverable'] or '没有生成'}", f"- 已放进 VTube Studio：{installed or '没有'}", "", "## 各步结果", ""]
    lines += [f"- {mark[s['status']]}｜{s['title']}：{s['detail']}" for s in steps_done]
    lines += ["", "## 还要人确认的", ""] + [f"- {item}" for item in look]
    (run / "转换报告.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    log(f"\n结果：{'失败' if failed else '自动检查通过'}。报告：{run / '转换报告.md'}")
    if deliverable.is_dir() and not failed:
        log(f"成品：{deliverable}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
