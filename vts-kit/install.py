"""Copy a finished model folder into VTube Studio, after a person has looked at the check images.

    python vts-kit/install.py                  the newest run of the package this kit sits in
    python vts-kit/install.py <run folder>     a specific vts-build/run-NN folder

Refuses a run whose automatic checks failed, and never overwrites a model folder that is already in
VTube Studio. VTube Studio lists the new model after its model list is reopened (or after a restart).
"""
import json
import shutil
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lib"))
import kit_paths  # noqa: E402

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def main():
    if len(sys.argv) > 1:
        run = Path(sys.argv[1]).resolve()
    else:
        runs = sorted((HERE.parent / "vts-build").glob("run-*"))
        if not runs:
            sys.exit("还没有转换过：先运行 python vts-kit/convert.py")
        run = runs[-1]
    report_file = run / "report.json"
    if not report_file.is_file():
        sys.exit(f"{run} 里没有 report.json：这次转换没有跑完")
    report = json.loads(report_file.read_text(encoding="utf-8"))
    if report["result"] != "automatic checks passed" or not report.get("deliverable"):
        sys.exit(f"{run.name} 有步骤失败，不能安装。看 {run / '转换报告.md'}")
    source = Path(report["deliverable"])
    if not source.is_dir():
        source = run / report["model_name"]  # the package folder was moved since the run
    if not source.is_dir():
        sys.exit(f"找不到成品文件夹：{source}")
    models = kit_paths.find_vts_models()
    if models is None:
        sys.exit("没找到 VTube Studio 的 Live2DModels 文件夹。请把这个文件夹手动复制进去：\n" + str(source))
    target = models / source.name
    if target.exists():
        sys.exit(f"{target} 已经存在，没有覆盖。用新名字重新转换：python vts-kit/convert.py --name 新名字")
    shutil.copytree(source, target)
    print(f"已复制到 {target}\n在 VTube Studio 里重新打开模型列表（或重启）就能看到「{report['model_name']}」。")


if __name__ == "__main__":
    main()
