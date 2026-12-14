# Installation, Packaging & Uninstallation Guide

- **Windows 10/11 (x64)**: `python scripts/build_windows.py` (requires PyInstaller + Inno Setup 6 `ISCC.exe`). Uninstall via Windows Settings -> Apps.
- **macOS (Apple Silicon / Intel)**: `python scripts/build_macos.py` (supports `APPLE_SIGN_IDENTITY` and `APPLE_NOTARY_PROFILE`). Uninstall by removing `Bacterial Genome Explorer.app` from `/Applications`.
- **Linux (x64 / ARM64)**: `python scripts/build_linux.py` (produces `.deb` via `dpkg-deb` and `.AppImage` via `appimagetool`). Uninstall `.deb` via `sudo apt remove bacterial-genome-explorer`.

## Platform Notes
- **NCBI Datasets CLI & BLAST+**: Official prebuilt binaries for Windows x64, macOS x64/arm64, Linux x64/arm64.
- **HMMER**: Native POSIX support on Linux/macOS; on Windows use WSL2/Conda or Levels A & B + remote CDD/InterProScan.
