"""The PSD2Live part of the route, as steps that take an open PSD2Live client."""
import collections
import json
import re
from pathlib import Path

from p2l_review import paged
import studio_tags as st

PLAIN = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
PREFIX = {"parameter": "Param", "mesh": "ArtMesh", "warp": "Warp", "rotation": "Rotation", "part": "Part",
          "param_group": "ParamGroup"}
EXPORT_SETTINGS = {"physics": "true", "user_data": "true", "display_info": "true",
                   "hidden_parts": "true", "hidden_meshes": "true", "guide_parts": "false"}


def tag_and_generate(c, parts_json):
    """Tag every layer by its studio part, set variants, regenerate the rig.

    Returns a list with one row per layer: name, tags, variant, how the tags were chosen.
    Layers the package's parts.json does not list are classified from their name alone.
    """
    context = st.context_of(parts_json)
    by_id = {p["id"]: p for p in parts_json.get("parts", [])}
    groups, variants, rows = {}, {}, []
    for layer in paged(c, "layers"):
        part = by_id.get(layer["name"]) or {"id": layer["name"]}
        tags, variant, how = st.classify(part, context)
        if layer["name"] not in by_id:
            how += "（parts.json 里没有这一层）"
        rows.append({"layer": layer["name"], "tags": tags, "variant": list(variant) if variant else None, "how": how})
        groups.setdefault(tuple(tags), []).append(layer["id"])
        if variant:
            variants[layer["id"]] = variant
    for tags, ids in groups.items():
        c.edit("layer_tag", layer_ids=ids, set=list(tags))
    for layer_id, (kind, parameter) in variants.items():
        c.edit("layer_set_variant", layer_id=layer_id, variant=kind, parameter=parameter)
    c.edit("rig_generate")
    return rows


def bake(c):
    """Apply the whole modifier stack so the generated rig becomes ordinary objects."""
    entries = c.call("modifier_stack", {})[0].get("entries") or []
    if entries:
        c.edit("modifier_apply", id=entries[-1]["id"], scope="prefix")
    return len(entries), len(c.call("modifier_stack", {})[0].get("entries") or [])


def _readable(kind, old, taken):
    text = old
    m = re.match(r"^modifier:(m\d+):([0-9a-fA-F]+)$", old)
    if m:
        try:
            text = bytes.fromhex(m.group(2)).decode("utf-8", "replace")
        except ValueError:
            text = m.group(2)
        text = text.split(":", 1)[1] if ":" in text else text
    words = [w for w in re.split(r"[^A-Za-z0-9]+", text) if w]
    base = "".join(w[:1].upper() + w[1:] for w in words) or "Obj"
    want = PREFIX.get(kind, "Obj")
    if not base.startswith(want):
        base = want + base
    base = base[:56]
    name, n = base, 2
    while name in taken:
        name = f"{base}_{n}"
        n += 1
    taken.add(name)
    return name


def plain_ids(c):
    """Rename every object whose id would not survive a 64-byte moc3 id field. Returns (done, refused)."""
    targets = []
    for o in paged(c, "objects"):
        t = str(o.get("target") or "")
        if ":" in t:
            targets.append(tuple(t.split(":", 1)))
    for p in paged(c, "parameters"):
        targets.append(("parameter", p["id"]))
    pool_of = lambda kind: "deformer" if kind in ("warp", "rotation") else kind  # noqa: E731
    taken = collections.defaultdict(set)
    for kind, oid in targets:
        taken[pool_of(kind)].add(oid)
    renames = [{"target": f"{kind}:{oid}", "id": _readable(kind, oid, taken[pool_of(kind)])}
               for kind, oid in targets if not PLAIN.match(oid)]
    done, refused = [], []
    if renames:
        try:
            c.edit("object_convert_id", renames=renames)
            done = renames
        except Exception:
            for r in renames:
                try:
                    c.edit("object_convert_id", renames=[r])
                    done.append(r)
                except Exception as exc:
                    refused.append({**r, "error": str(exc)[:300]})
    return done, refused


def meshes_by_layer(c):
    """{layer name: mesh id} for every mesh, as the ids stand now."""
    return {o["name"]: str(o["target"]).split(":", 1)[1] for o in paged(c, "objects")
            if str(o.get("target", "")).startswith("mesh:") and o.get("name")}


def bind_like(c, mesh_id, model_mesh_id, in_front=True):
    """Put one mesh under the same deformer as another, keeping where it shows at the default pose,
    and draw it just in front of (or behind) that mesh. Returns what it did."""
    info = c.call("workspace_inspect", {"target": f"mesh:{model_mesh_id}"})[0]
    parent, order = info["parent"], int(info["static"]["draw_order"])
    c.edit("object_edit_appearance", edits=[{"action": "bind", "kind": "mesh", "id": mesh_id,
                                             "parent_id": parent, "space": "canvas"}])
    taken = {int(c.call("workspace_inspect", {"target": o["target"]})[0]["static"]["draw_order"])
             for o in paged(c, "objects") if str(o.get("target", "")).startswith("mesh:")}
    step = 1 if in_front else -1
    want = order + 5 * step
    while want in taken:
        want += step
    c.edit("rig_edit_structure", edits=[{"action": "static", "kind": "mesh", "id": mesh_id, "draw_order": want}])
    after = c.call("workspace_inspect", {"target": f"mesh:{mesh_id}"})[0]
    return {"mesh": mesh_id, "parent": after["parent"], "draw_order": after["static"]["draw_order"],
            "model_draw_order": order}


def rig_pout(c, meshes):
    """Bind the studio's pout layer to the closed mouth and give it a size parameter.

    Returns None when the character has no pout layer or no closed mouth, otherwise what was done.
    """
    pout, anchor = meshes.get(st.POUT_LAYER), meshes.get(st.POUT_ANCHOR_LAYER)
    if not pout or not anchor:
        return None
    done = {"bound": bind_like(c, pout, anchor), "size_axis": None}
    scale = {"type": "scale", "factors": st.POUT_SMALL, "pivot": [0.5, 0.5]}
    # the size shape is keyed on both states of the show/hide parameter when PSD2Live asks for that
    for keys in ([{st.POUT_TOGGLE: 0}, {st.POUT_TOGGLE: 1}], [None]):
        shapes = [{"target": f"mesh:{pout}", "value": 0, "operations": [scale], **({"key": k} if k else {})} for k in keys]
        try:
            c.edit("author_axis", summary="Pout layer size for small and full pouts", parameter=st.POUT_SIZE, shapes=shapes)
            done["size_axis"] = st.POUT_SIZE["id"]
            break
        except Exception as exc:
            done["size_axis_error"] = str(exc)[:300]
    return done


def export_vts(c, out: Path):
    """Export with the vtube-studio target. Returns the loss rows of the export report."""
    out.mkdir(parents=True, exist_ok=True)
    c.call("project_export_target", {"state": c.state(), "target": "vtube-studio",
                                     "output_directory": str(out), "settings": EXPORT_SETTINGS})
    report = json.loads(next(out.glob("*.vtube-studio.report.json")).read_text(encoding="utf-8"))
    return report["losses"]
