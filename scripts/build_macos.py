from __future__ import annotations

import platform
import subprocess
from pyinstaller_common import ROOT, get_release_version, run_pyinstaller


def build_icns_if_possible() -> None:
    png = ROOT / "app" / "resources" / "icons" / "app_icon.png"
    icns = ROOT / "app" / "resources" / "icons" / "app_icon.icns"
    if icns.exists() or not png.exists():
        return
    iconset = ROOT / "build" / "app_icon.iconset"
    iconset.mkdir(parents=True, exist_ok=True)
    for sz in (16, 32, 128, 256, 512):
        subprocess.run(["sips", "-z", str(sz), str(sz), str(png), "--out", str(iconset / f"icon_{sz}x{sz}.png")], check=False)
        sz2 = sz * 2
        if sz2 <= 512:
            subprocess.run(["sips", "-z", str(sz2), str(sz2), str(png), "--out", str(iconset / f"icon_{sz}x{sz}@2x.png")], check=False)
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(icns)], check=False)


def main() -> None:
    version = get_release_version()
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    build_icns_if_possible()
    icns = ROOT / "app" / "resources" / "icons" / "app_icon.icns"
    run_pyinstaller(
        f"macos-{arch}",
        icon_path=icns if icns.exists() else None,
        extra_args=["--osx-bundle-identifier", "org.bioinformatics.bacterialgenomeexplorer"],
    )
    subprocess.run(["bash", str(ROOT / "installer" / "macos" / "build_dmg.sh"), arch, version], check=True)


if __name__ == "__main__":
    main()
