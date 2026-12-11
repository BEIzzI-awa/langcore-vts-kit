"""Check what the conversion needs on this computer, and download what is missing.

    python vts-kit/setup.py              only checks and lists; changes nothing
    python vts-kit/setup.py --install    downloads and installs everything that is missing
    python vts-kit/setup.py --json       the same check as machine-readable JSON

Everything goes into one folder shared by all exports (default: ~/.langcore-vts-kit, or the folder
named by the VTS_KIT_TOOLS variable), so the downloads happen once. Nothing is installed system-wide
and nothing needs administrator rights. Deleting that folder removes everything this script added.

Exit code: 0 everything required is there, 3 something required is missing, 1 a download failed.
"""
import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import kit_paths  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ARM = platform.machine().lower() in ("arm64", "aarch64")
PSD2LIVE = {
    "name": f"PSD2Live {kit_paths.PSD2LIVE_VERSION}（把 PSD 自动绑定成 Live2D 模型的开源软件，GPL-3.0）",
    "page": "https://github.com/tsunehimatoi/psd2live/releases/tag/v3.8.2",
    "url": "https://github.com/tsunehimatoi/psd2live/releases/download/v3.8.2/PSD2Live-3.8.2-windows-"
           + ("arm64" if ARM else "x64") + "-portable.zip",
    "sha256": "5d3c4ec99d47ed9ecfa5b289f8c2567a44790a9e3e095bdb1e5b46535b4013c3" if ARM
              else "6714f777cbaaaeda413e44c430327b460984c26d3dd29e70ae8ce3cd9fcbc700",
    "size": 152257587 if ARM else 155446932,
}
NODE = {
    "name": "Node.js 22.24.0 便携版（读取导出模型、做检查用）",
    "page": "https://nodejs.org/dist/v22.24.0/",
    "url": "https://nodejs.org/dist/v22.24.0/node-v22.24.0-win-" + ("arm64" if ARM else "x64") + ".zip",
    "sha256": "05f458a6f16a9f035b1ee8e007416892b081fc3e3ce89f8f60feba99a8efae61" if ARM
              else "4263b6f719b291ceec663d4416100e745429f3981e76eb97d362409e635e3366",
    "size": 35732120,
}
VENDOR = {
    "core": {
        "name": "Live2D Cubism Core（Live2D 官方运行库，读 moc3 用；按 Live2D 的专有许可使用，只下载到本机、不随包分发）",
        "page": "https://www.live2d.com/eula/live2d-proprietary-software-license-agreement_en.html",
        "url": "https://cubism.live2d.com/sdk-web/cubismcore/live2dcubismcore.min.js",
        "sha256": None,  # Live2D updates this file in place; there is no fixed hash to pin
        "size": 210000,
    },
    "pixi": {
        "name": "PixiJS 6.5.10（出表情检查图用，MIT）",
        "page": "https://www.npmjs.com/package/pixi.js/v/6.5.10",
        "url": "https://cdn.jsdelivr.net/npm/pixi.js@6.5.10/dist/browser/pixi.min.js",
        "sha256": "403f2f2ee8145fa17f60c5c89403056efe2680e5096ec2762036486914ed19c5",
        "size": 460333,
    },
    "pixi_live2d": {
        "name": "pixi-live2d-display 0.4.0（出表情检查图用，MIT）",
        "page": "https://www.npmjs.com/package/pixi-live2d-display/v/0.4.0",
        "url": "https://cdn.jsdelivr.net/npm/pixi-live2d-display@0.4.0/dist/cubism4.min.js",
        "sha256": "af1267e6d52759b245766c578d905bfa025b532d5c3cc727c370957c4409e21b",
        "size": 119922,
    },
}
PIP_PACKAGES = {"PIL": "pillow", "numpy": "numpy", "playwright": "playwright"}


def _mb(size):
    return f"{size / 1048576:.1f} MB" if size >= 1048576 else f"{size / 1024:.0f} KB"


def _modules(python):
    """Which of the Python packages the given interpreter can import."""
    code = ("import importlib.util, json; print(json.dumps({n: importlib.util.find_spec(n) is not None "
            "for n in ('PIL', 'numpy', 'playwright')}))")
    done = subprocess.run([str(python), "-c", code], capture_output=True, text=True)
    return json.loads(done.stdout) if done.returncode == 0 else {name: False for name in PIP_PACKAGES}


def check():
    """One row per component: id, required, ok, detail, and for missing ones what --install would do."""
    rows = []
    add = lambda **row: rows.append(row)  # noqa: E731
    add(id="windows", required=True, ok=os.name == "nt", detail=platform.platform(),
        fix=None if os.name == "nt" else "这套工具只能在 Windows 上跑（PSD2Live 的进程管理和 VTube Studio 都按 Windows 写的）")
    add(id="python", required=True, ok=sys.version_info >= (3, 9), detail=sys.version.split()[0],
        fix=None if sys.version_info >= (3, 9) else "需要 Python 3.9 或更新")

    tool = kit_paths.find_psd2live()
    add(id="psd2live", required=True, ok=tool is not None, detail=str(tool) if tool else "没找到",
        fix=None if tool else {"download": PSD2LIVE, "to": str(kit_paths.psd2live_dir())})

    node = kit_paths.find_node()
    add(id="node", required=True, ok=node is not None, detail=node or "没找到",
        fix=None if node else {"download": NODE, "to": str(kit_paths.tools_root())})

    vendor = kit_paths.find_vendor()
    for key, spec in VENDOR.items():
        add(id=f"vendor:{key}", required=key == "core", ok=vendor[key] is not None,
            detail=str(vendor[key]) if vendor[key] else "没找到",
            fix=None if vendor[key] else {"download": spec, "to": str(kit_paths.vendor_dir() / kit_paths.VENDOR_FILES[key])})

    python = kit_paths.venv_python() or sys.executable
    have = _modules(python)
    for module, package in PIP_PACKAGES.items():
        add(id=f"python:{package}", required=module != "playwright", ok=have[module],
            detail=f"{python}" if have[module] else "没装",
            fix=None if have[module] else {"pip": package, "into": str(kit_paths.venv_dir())})

    channel = kit_paths.find_browser_channel()
    add(id="browser", required=False, ok=channel is not None, detail=channel or "没找到 Chrome 或 Edge",
        fix=None if channel else "出表情检查图需要 Chrome 或 Edge；Windows 自带 Edge，一般不会缺")
    add(id="javac", required=False, ok=shutil.which("javac") is not None, detail=shutil.which("javac") or "没有 JDK",
        fix=None if shutil.which("javac") else "可以没有：只影响 PSD2Live 的 Java 偏好设置是否和本机隔离")
    models = kit_paths.find_vts_models()
    add(id="vtube-studio", required=False, ok=models is not None, detail=str(models) if models else "没找到",
        fix=None if models else "没装 VTube Studio 也能转换，只是不能自动把模型放进去（Steam 上免费安装）")
    return rows


def show(rows):
    print(f"工具目录：{kit_paths.tools_root()}")
    for row in rows:
        mark = "有  " if row["ok"] else ("缺  " if row["required"] else "可选")
        print(f"[{mark}] {row['id']:<24} {row['detail']}")
        fix = row.get("fix")
        if isinstance(fix, dict) and "download" in fix:
            d = fix["download"]
            print(f"        要下载：{d['name']}\n        来源：{d['url']}\n        大小：约 {_mb(d['size'])}，放到 {fix['to']}")
        elif isinstance(fix, dict):
            print(f"        要安装 Python 包 {fix['pip']}（来自 pypi.org），装进 {fix['into']}")
        elif fix:
            print(f"        {fix}")
    missing = [row["id"] for row in rows if row["required"] and not row["ok"]]
    print("\n必需的都齐了。" if not missing else f"\n必需但缺少：{', '.join(missing)}。运行 python vts-kit/setup.py --install 一次装齐。")
    return missing


def download(spec, target: Path):
    """Download to a .part file, check size and hash, then move into place."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    print(f"下载 {spec['url']}（约 {_mb(spec['size'])}）", flush=True)
    digest, got, step = hashlib.sha256(), 0, 0
    request = urllib.request.Request(spec["url"], headers={"User-Agent": "vts-kit-setup"})
    with urllib.request.urlopen(request, timeout=60) as response, open(part, "wb") as f:
        while True:
            block = response.read(1 << 20)
            if not block:
                break
            f.write(block)
            digest.update(block)
            got += len(block)
            if got // (20 << 20) > step:
                step = got // (20 << 20)
                print(f"   {_mb(got)}", flush=True)
    if spec["sha256"] and digest.hexdigest() != spec["sha256"]:
        part.unlink()
        raise RuntimeError(f"校验不一致，文件已删除：{spec['url']}\n   应为 {spec['sha256']}\n   实际 {digest.hexdigest()}")
    if not spec["sha256"] and got < 50000:
        part.unlink()
        raise RuntimeError(f"下载到的文件太小（{got} 字节），已删除：{spec['url']}")
    os.replace(part, target)
    return target


def unzip(archive: Path, into: Path):
    into.mkdir(parents=True, exist_ok=True)
    root = into.resolve()
    with zipfile.ZipFile(archive) as z:
        for member in z.infolist():
            if not (root / member.filename).resolve().is_relative_to(root):
                raise RuntimeError(f"压缩包里有越界路径：{member.filename}")
        z.extractall(into)
    archive.unlink()


def install(rows):
    by_id = {row["id"]: row for row in rows}
    cache = kit_paths.tools_root() / "downloads"
    if not by_id["psd2live"]["ok"]:
        archive = download(PSD2LIVE, cache / "psd2live.zip")
        unzip(archive, kit_paths.psd2live_dir())
    if not by_id["node"]["ok"]:
        archive = download(NODE, cache / "node.zip")
        unzip(archive, kit_paths.tools_root())
    for key, spec in VENDOR.items():
        if not by_id[f"vendor:{key}"]["ok"]:
            if key == "core":
                print("Live2D Cubism Core 按 Live2D 的专有软件许可使用：" + spec["page"])
            download(spec, kit_paths.vendor_dir() / kit_paths.VENDOR_FILES[key])
    wanted = [package for module, package in PIP_PACKAGES.items() if not by_id[f"python:{package}"]["ok"]]
    if wanted:
        python = kit_paths.venv_python()
        if python is None:
            print(f"新建 Python 环境 {kit_paths.venv_dir()}", flush=True)
            subprocess.run([sys.executable, "-m", "venv", str(kit_paths.venv_dir())], check=True)
            python = kit_paths.venv_python()
            wanted = list(PIP_PACKAGES.values())  # a fresh environment needs all three
        print("安装 Python 包：" + " ".join(wanted), flush=True)
        subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check", *wanted], check=True)
    shutil.rmtree(cache, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description="检查并安装转换需要的组件")
    ap.add_argument("--install", action="store_true", help="下载并安装缺少的组件")
    ap.add_argument("--json", action="store_true", help="只输出 JSON")
    args = ap.parse_args()
    rows = check()
    if args.install:
        blockers = [row for row in rows if row["id"] in ("windows", "python") and not row["ok"]]
        if blockers:
            show(rows)
            sys.exit(3)
        try:
            install(rows)
        except Exception as exc:
            print(f"\n安装中断：{exc}")
            sys.exit(1)
        rows = check()
    if args.json:
        print(json.dumps({"tools": str(kit_paths.tools_root()), "components": rows}, ensure_ascii=False, indent=1))
        sys.exit(0 if all(row["ok"] or not row["required"] for row in rows) else 3)
    sys.exit(3 if show(rows) else 0)


if __name__ == "__main__":
    main()
