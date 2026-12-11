"""Where the kit keeps the tools it downloads, and how to find the ones already on the machine.

Everything the kit downloads goes under one folder shared by all exports, so the 150 MB PSD2Live
download happens once: ~/.langcore-vts-kit, or the folder named by the VTS_KIT_TOOLS variable.
"""
import os
import shutil
from pathlib import Path

PSD2LIVE_VERSION = "3.8.2"
VENDOR_FILES = {
    "core": "live2dcubismcore.min.js",
    "pixi": "pixi-6.5.10.min.js",
    "pixi_live2d": "pixi-live2d-display-0.4.0.cubism4.min.js",
}


def tools_root() -> Path:
    return Path(os.environ.get("VTS_KIT_TOOLS") or Path.home() / ".langcore-vts-kit")


def psd2live_dir() -> Path:
    return tools_root() / f"psd2live-{PSD2LIVE_VERSION}"


def find_psd2live():
    """Folder that holds PSD2Live.exe and app/resources/mcp_proxy.py, or None."""
    base = psd2live_dir()
    if not base.is_dir():
        return None
    for exe in [base / "PSD2Live.exe", *base.glob("*/PSD2Live.exe"), *base.glob("*/*/PSD2Live.exe")]:
        if exe.is_file() and (exe.parent / "app" / "resources" / "mcp_proxy.py").is_file():
            return exe.parent
    return None


def vendor_dir() -> Path:
    return tools_root() / "vendor"


def find_vendor():
    """{key: path or None} for the three browser libraries."""
    return {key: (vendor_dir() / name if (vendor_dir() / name).is_file() else None) for key, name in VENDOR_FILES.items()}


def find_node():
    """node on PATH, or the portable one setup.py unpacked into the tools folder."""
    found = shutil.which("node")
    if found:
        return found
    for exe in sorted(tools_root().glob("node-*/node.exe")) + sorted(tools_root().glob("node-*/*/node.exe")):
        return str(exe)
    return None


def venv_dir() -> Path:
    return tools_root() / "venv"


def venv_python():
    """The kit's own Python environment, when setup.py had to make one."""
    exe = venv_dir() / "Scripts" / "python.exe"
    return exe if exe.is_file() else None


def find_browser_channel():
    """A Chromium browser already installed that playwright can drive: 'chrome', 'msedge' or None."""
    roots = [os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")]
    for channel, rel in (("chrome", r"Google\Chrome\Application\chrome.exe"), ("msedge", r"Microsoft\Edge\Application\msedge.exe")):
        if any(r and (Path(r) / rel).is_file() for r in roots):
            return channel
    return None


def find_vts_models():
    """VTube Studio's Live2DModels folder in any Steam library, or None."""
    libraries = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            libraries.append(Path(winreg.QueryValueEx(key, "SteamPath")[0]))
    except OSError:
        pass
    except ImportError:
        pass
    for steam in list(libraries):
        vdf = steam / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            for line in vdf.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.strip().split('"')
                if len(parts) >= 4 and parts[1] == "path":
                    libraries.append(Path(parts[3].replace("\\\\", "\\")))
    for lib in libraries:
        models = lib / "steamapps" / "common" / "VTube Studio" / "VTube Studio_Data" / "StreamingAssets" / "Live2DModels"
        if models.is_dir():
            return models
    return None


def python_modules():
    """{module: importable?} for the optional and required Python packages."""
    import importlib.util
    return {name: importlib.util.find_spec(name) is not None for name in ("PIL", "numpy", "playwright")}
