from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def reveal_in_file_manager(target_path: str | Path) -> bool:
    """Opens the OS file manager and highlights the file or opens the directory."""
    if not target_path:
        return False
    p = Path(target_path)
    if not p.exists():
        if p.parent.exists():
            p = p.parent
        else:
            return False

    try:
        if sys.platform == "win32":
            if p.is_file():
                subprocess.Popen(["explorer", "/select,", str(p.resolve())])
            else:
                os.startfile(str(p.resolve()))  # type: ignore[attr-defined]
            return True
        if sys.platform == "darwin":
            if p.is_file():
                subprocess.Popen(["open", "-R", str(p.resolve())])
            else:
                subprocess.Popen(["open", str(p.resolve())])
            return True
        folder = p.parent if p.is_file() else p
        subprocess.Popen(["xdg-open", str(folder.resolve())])
        return True
    except OSError:
        return False
