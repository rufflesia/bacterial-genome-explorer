from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from pyinstaller_common import ROOT, get_release_version, run_pyinstaller


def find_iscc() -> str | None:
    found = shutil.which("ISCC") or shutil.which("iscc")
    if found:
        return found
    for cand in [
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ]:
        if cand.is_file():
            return str(cand)
    return None


def main() -> None:
    version = get_release_version()
    icon = ROOT / "app" / "resources" / "icons" / "app_icon.ico"
    dist_dir = run_pyinstaller("windows-x64", icon_path=icon)
    print(f"Windows bundle built at: {dist_dir}")

    iscc = find_iscc()
    iss = ROOT / "installer" / "windows" / "bacterial_genome_explorer.iss"
    if iscc:
        subprocess.run([iscc, f"/DMyAppVersion={version}", str(iss)], check=True)
        print(f"Windows installer created for v{version} in dist/installers/")
    else:
        raise FileNotFoundError(
            f'Inno Setup 6 (ISCC.exe) not found. Install Inno Setup 6 and run: ISCC /DMyAppVersion={version} "{iss}"'
        )


if __name__ == "__main__":
    main()
