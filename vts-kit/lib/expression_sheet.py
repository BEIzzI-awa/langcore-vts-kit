"""Render every expression of a finished model folder, from the files VTube Studio will load.

Each expression is applied the way a Cubism runtime applies an exp3 (Add / Multiply / Overwrite) on
top of three starting poses: at rest, mouth open with the mouth pushed sideways (what face tracking
does while talking), and head turned. One row per expression, one column per starting pose.

usage: python expression_sheet.py <vendor dir> <model folder> <out dir> <face x0,y0,x1,y1> [rows per sheet = 4]
  vendor dir   live2dcubismcore.min.js, pixi and pixi-live2d-display (setup.py puts them there)
  face         the part of the canvas each tile shows, as fractions of the canvas
Prints one line per image written. Exit code 3 means no browser could be started.
"""
import http.server
import io
import json
import socketserver
import sys
import threading
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kit_paths  # noqa: E402

vendor, folder, out = (Path(a).resolve() for a in sys.argv[1:4])
FACE = tuple(float(v) for v in sys.argv[4].split(","))
rows_per_sheet = int(sys.argv[5]) if len(sys.argv) > 5 else 4
out.mkdir(parents=True, exist_ok=True)

model3_path = next(folder.glob("*.model3.json"))
model3 = json.loads(model3_path.read_text(encoding="utf-8"))
BASES = [("静止", {}), ("说话中：张嘴 0.7、嘴偏右 0.6", {"ParamMouthOpenY": 0.7, "ParamMouthX": 0.6}),
         ("转头：左右 30、上下 -15", {"ParamAngleX": 30, "ParamAngleY": -15})]
TILE_W, MAX_EDGE = 520, 1800  # rendered page is capped: software WebGL gets slow on large canvases
BROWSER_ARGS = ["--mute-audio", "--use-gl=angle", "--use-angle=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]


class Handler(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, path):
        path = path.split("?", 1)[0]
        if path.startswith("/vendor/"):
            return str(vendor / path[len("/vendor/"):])
        if path.startswith("/model/"):
            return str(folder / path[len("/model/"):])
        return str(HERE / "moc_viewer.html")

    def log_message(self, *args):
        pass


def apply(base, defaults, exp3):
    pose = {**defaults, **base}
    for p in exp3["Parameters"]:
        if p["Id"] not in pose:
            continue
        v = pose[p["Id"]]
        pose[p["Id"]] = {"Add": v + p["Value"], "Multiply": v * p["Value"], "Overwrite": p["Value"]}[p.get("Blend", "Add")]
    return pose


def launch(pw):
    """An installed Chrome or Edge first, then a browser playwright downloaded itself."""
    errors = []
    for channel in [kit_paths.find_browser_channel(), None]:
        try:
            return pw.chromium.launch(headless=True, args=BROWSER_ARGS, **({"channel": channel} if channel else {}))
        except Exception as exc:
            errors.append(f"{channel or 'playwright chromium'}: {str(exc).splitlines()[0]}")
    print("no browser could be started:", "; ".join(errors))
    sys.exit(3)


def load(page, port, w, h):
    page.set_viewport_size({"width": w, "height": h})
    page.goto(f"http://127.0.0.1:{port}/?model=/model/{model3_path.name}&w={w}&h={h}")
    page.wait_for_function("window.__ready || window.__error", timeout=60000)
    if page.evaluate("window.__error"):
        sys.exit("viewer error: " + page.evaluate("window.__error"))


with socketserver.TCPServer(("127.0.0.1", 0), Handler) as httpd:
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    with sync_playwright() as pw:
        browser = launch(pw)
        page = browser.new_page()
        load(page, port, 400, 400)  # small first load, only to read the model's canvas size
        dims = page.evaluate("""(async () => {
            const buf = await (await fetch('/model/' + %s)).arrayBuffer();
            const moc = Live2DCubismCore.Moc.fromArrayBuffer(buf); const m = Live2DCubismCore.Model.fromMoc(moc);
            return [m.canvasinfo.CanvasWidth, m.canvasinfo.CanvasHeight];
        })()""" % json.dumps(model3["FileReferences"]["Moc"]))
        scale = min(1.5, MAX_EDGE / max(dims))
        w, h = int(dims[0] * scale), int(dims[1] * scale)
        load(page, port, w, h)
        defaults = {p["id"]: p["def"] for p in page.evaluate("window.__params")}
        clip = {"x": FACE[0] * w, "y": FACE[1] * h, "width": (FACE[2] - FACE[0]) * w, "height": (FACE[3] - FACE[1]) * h}

        def shot(pose):
            page.evaluate("p => window.setPose(p)", pose)
            img = Image.open(io.BytesIO(page.screenshot(clip=clip))).convert("RGB")
            return img.resize((TILE_W, round(img.height * TILE_W / img.width)), Image.LANCZOS)

        rows = [("（不开表情）", [shot({**defaults, **b}) for _, b in BASES])]
        for e in model3["FileReferences"].get("Expressions", []):
            exp3 = json.loads((folder / e["File"]).read_text(encoding="utf-8"))
            rows.append((e["Name"], [shot(apply(b, defaults, exp3)) for _, b in BASES]))
        browser.close()
    httpd.shutdown()

font = None
for candidate in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/simsun.ttc"):
    if Path(candidate).is_file():
        font = ImageFont.truetype(candidate, 22)
        break
font = font or ImageFont.load_default()
th, bar = rows[0][1][0].height, 34
for n in range(0, len(rows), rows_per_sheet):
    part = rows[n:n + rows_per_sheet]
    sheet = Image.new("RGB", (TILE_W * len(BASES), (th + bar) * len(part)), "#1e2028")
    draw = ImageDraw.Draw(sheet)
    for r, (name, tiles) in enumerate(part):
        for c, tile in enumerate(tiles):
            draw.text((c * TILE_W + 8, r * (th + bar) + 3), f"{name} · {BASES[c][0]}", fill="white", font=font)
            sheet.paste(tile, (c * TILE_W, r * (th + bar) + bar))
    path = out / f"expressions_{n // rows_per_sheet + 1}.png"
    sheet.save(path)
    print("wrote", path, sheet.size)
