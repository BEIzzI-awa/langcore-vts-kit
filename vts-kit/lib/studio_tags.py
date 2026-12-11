"""Say what each studio part is, in the tag words PSD2Live's rig generators read.

PSD2Live guesses a layer's role from its name. The studio's part ids (eye_L_sclera, mouth_cavity,
hair_side_R ...) are not names it knows - untagged, every eye layer ends up as "iris".

    classify(part, context) -> (tags, variant, how)

part     one entry of the package's parts.json: id, group, order, bounds, hidden
context  from context_of(parts.json): the draw order of the face and the height of the neck
variant  None, or ("toggle", parameter id) for a layer a parameter shows and hides
how      "rule" when the id matched RULES, otherwise "guess: ..." saying what the guess used

Rules are tried in order; the first match wins. To teach the kit a new kind of part, add a rule.
"""
import re

SIDE = {"L": "left", "R": "right"}

# The pout layer is the studio's alternate open mouth. It gets no part tag on purpose, so the
# generators leave it alone:
# - as {mouth, closed} or {mouth, open} the mouth rig keys it on ParamMouthX and friends at full
#   opacity, and it pops in whenever the mouth moves sideways;
# - as {face, detail} it gets a face-detail parallax 1.6x the mouth's and slides off the mouth when
#   the head turns.
# The build binds it to the closed mouth's deformer afterwards and adds a size parameter.
POUT_LAYER, POUT_ANCHOR_LAYER = "mouth_pout", "mouth_closed"
POUT_TOGGLE = "ParamMouthPucker"
POUT_SIZE = {"id": "ParamMouthPoutSize", "name": "嘟嘴大小", "min": 0, "max": 1, "default": 1}
POUT_SMALL = [0.62, 0.55]  # x, y scale of the pout layer at ParamMouthPoutSize = 0

# (regex on the part id, tags without the side, variant)
RULES = [
    (r"^(back_hair|hair_back)", ["hair", "back"], None),
    (r"^hair_(pony|twin)", ["hair", "back", "ponytail"], None),
    (r"^hair_braid", ["hair", "back", "braid"], None),
    (r"^hair_bangs", ["hair", "front"], None),
    (r"^hair_side", ["hair", "front", "side"], None),
    (r"^hair_front", ["hair", "front"], None),
    (r"^ahoge", ["hair", "front", "ahoge"], None),
    (r"^(cat_ear|animal_ear|kemono|head_fin|horn)", ["headwear", "animal"], None),
    (r"(^bow_head|hairpin|hair_clip|headband|headdress|crown|tiara|(^|_)hat($|_))", ["headwear"], None),
    (r"^(glasses|eyewear)", ["eyewear"], None),
    (r"^ear_", ["ear"], None),
    (r"^face_base", ["face"], None),
    (r"^(face_shadow|cheek|blush)", ["face", "detail", "blush"], None),
    (r"^nose", ["nose"], None),
    (r"^eye_[LR]_sclera", ["eye", "white"], None),
    (r"^eye_[LR]_iris", ["eye", "iris"], None),
    (r"^eye_[LR]_pupil", ["eye", "iris", "pupil"], None),
    (r"^eye_[LR]_highlight", ["eye", "iris", "highlight"], None),
    (r"^eye_[LR]_starry", ["eye", "iris", "highlight"], ("toggle", "ParamEyeStarry")),
    (r"^eye_[LR]_lashes_upper", ["eye", "lash"], None),
    (r"^eye_[LR]_lashes_lower", ["eye", "lash", "lower"], None),
    (r"^eye_[LR]_crease", ["eye", "lash", "lid"], None),
    (r"^eye_[LR]_closed", ["eye", "closed"], None),
    (r"^brow_", ["brow"], None),
    (r"^mouth_cavity", ["mouth", "open"], None),
    (r"^mouth_lip_open", ["mouth", "open"], None),
    (r"^mouth_teeth", ["mouth", "teeth", "upper"], None),
    (r"^mouth_tongue", ["mouth", "tongue"], None),
    (r"^mouth_closed", ["mouth", "closed"], None),
    (r"^mouth_pout", ["studio_pout"], ("toggle", POUT_TOGGLE)),
    (r"^neck", ["neck"], None),
    (r"^body_inner", ["top"], None),
    (r"^(jacket|bodice|shirt|coat|dress|torso|apron|cardigan|vest|hoodie|sweater)", ["top"], None),
    (r"^skirt", ["bottom", "skirt"], None),
    (r"^(pants|shorts)", ["bottom"], None),
    (r"^arm_", ["arm"], None),
    (r"^(hand|glove|sleeve)", ["arm"], None),
    (r"^leg", ["leg"], None),
    (r"^(shoe|foot|boot|sock)", ["foot"], None),
    (r"(^|_)tail($|_)", ["tail"], None),
    (r"(^|_)wings?($|_)", ["wings"], None),
    (r"pouch|pendant|charm", ["bottom", "pendant"], None),
    (r"(^|_)(ribbon|bow)($|_)", ["top", "ribbon"], None),
    (r"^strap", ["top", "pendant"], None),
]


def side_of(part_id: str):
    m = re.search(r"(?:^|_)([LR])(?:_|$)", part_id)
    return SIDE[m.group(1)] if m else None


def show_parameter(part_id: str) -> str:
    words = [w for w in re.split(r"[^A-Za-z0-9]+", part_id) if w]
    return ("ParamShow" + "".join(w[:1].upper() + w[1:] for w in words))[:60]


def context_of(parts_json: dict) -> dict:
    parts = parts_json.get("parts", [])
    face = next((p for p in parts if p["id"].startswith("face_base")), None)
    neck = (parts_json.get("anchors") or {}).get("neckPivot")
    return {"face_order": face["order"] if face else None, "neck_y": neck[1] if neck else None}


def _guess(part: dict, context: dict):
    """Tags for an id no rule knows, from the studio's own group and where the part sits."""
    group, bounds = part.get("group"), part.get("bounds") or {}
    centre_y = bounds.get("y", 0) + bounds.get("h", 0) / 2
    above_neck = context.get("neck_y") is not None and centre_y < context["neck_y"]
    behind_face = context.get("face_order") is not None and part.get("order", 0) < context["face_order"]
    if group == "hair":
        return (["hair", "back"], "分组是头发，画在脸后面") if behind_face else (["hair", "front"], "分组是头发，画在脸前面")
    if group == "face":
        return ["face", "detail"], "分组是五官，当作脸部细节"
    if group == "head":
        return ["face"], "分组是头部，当作脸"
    if group == "body":
        return (["neck"], "分组是身体，位置在脖子以上") if above_neck else (["top"], "分组是身体，当作上衣")
    if above_neck:
        return ["headwear"], "位置在脖子以上，当作头饰（跟着头动）"
    return ["object"], "位置在脖子以下，当作道具（跟着身体动）"


def classify(part: dict, context: dict):
    part_id = part["id"]
    tags, variant, how = None, None, "rule"
    for pattern, rule_tags, rule_variant in RULES:
        if re.search(pattern, part_id):
            tags, variant = list(rule_tags), rule_variant
            break
    if tags is None:
        tags, reason = _guess(part, context)
        how = "guess: " + reason
    if "shadow" in part_id and "shadow" not in tags:
        tags.append("shadow")
    side = side_of(part_id)
    if side and tags != ["studio_pout"]:
        tags.append(side)
    if variant is None and part.get("hidden"):
        variant = ("toggle", show_parameter(part_id))
    return tags, variant, how
