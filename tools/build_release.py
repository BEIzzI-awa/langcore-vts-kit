"""Build the release archive: dist/langcore-vts-kit-<version>.zip, holding the vts-kit/ folder.

    python tools/build_release.py

The archive is what the studio's export package downloads (its get-vts-kit.py pins the version and
the SHA-256 printed here). Entries are sorted and carry a fixed timestamp, so the same files always
give the same archive.
"""
import hashlib
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KIT = ROOT / "vts-kit"
version = (KIT / "VERSION").read_text(encoding="utf-8").strip()
out = ROOT / "dist" / f"langcore-vts-kit-{version}.zip"
out.parent.mkdir(exist_ok=True)

files = sorted(p for p in KIT.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc")
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for path in files:
        data = path.read_bytes()
        if b"\r\n" in data:
            sys.exit(f"{path} has CRLF line endings; the kit ships LF")
        info = zipfile.ZipInfo(path.relative_to(ROOT).as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        z.writestr(info, data)
print(f"{out}\nfiles {len(files)}  bytes {out.stat().st_size}\nsha256 {hashlib.sha256(out.read_bytes()).hexdigest()}")
