from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def get_release_version() -> str:
    env_ver = os.environ.get("BGE_VERSION", "").strip().lstrip("v")
    if env_ver:
        return env_ver
    sys.path.insert(0, str(ROOT))
    from app.core.config import APP_VERSION
    return APP_VERSION


def run_pyinstaller(platform_tag: str, icon_path: Path | None = None, extra_args: list[str] | None = None) -> Path:
    sep = ";" if os.name == "nt" else ":"
    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
        "--name", "BacterialGenomeExplorer",
        "--add-data", f"{ROOT / 'app' / 'resources'}{sep}app/resources",
        "--collect-data", "certifi",
        "--hidden-import", "PySide6.QtSvg",
        "--hidden-import", "openpyxl",
        "--hidden-import", "Bio.SeqIO",
        "--hidden-import", "pydantic",
        "--hidden-import", "certifi",
        "--distpath", str(ROOT / "dist" / platform_tag),
        "--workpath", str(ROOT / "build" / platform_tag),
    ]
    if icon_path and icon_path.exists():
        cmd.extend(["--icon", str(icon_path)])
    if extra_args:
        cmd.extend(extra_args)
    cmd.append(str(ROOT / "app" / "main.py"))

    print("Running PyInstaller:", " ".join(cmd))
    subprocess.run(cmd, check=True, cwd=str(ROOT))
    return ROOT / "dist" / platform_tag / "BacterialGenomeExplorer"
