from __future__ import annotations

import platform
import subprocess
from pyinstaller_common import ROOT, get_release_version, run_pyinstaller


def main() -> None:
    version = get_release_version()
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    run_pyinstaller(f"linux-{arch}")
    subprocess.run(["bash", str(ROOT / "installer" / "linux" / "build_appimage_deb.sh"), arch, version], check=True)


if __name__ == "__main__":
    main()
