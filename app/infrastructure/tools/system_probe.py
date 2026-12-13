from __future__ import annotations

import platform
import shutil
import socket
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

from app.infrastructure.filesystem.atomic_io import check_directory_writable


@dataclass
class SystemReport:
    os_name: str
    os_version: str
    os_release: str
    architecture: str
    normalized_platform: str
    normalized_arch: str
    python_version: str
    total_ram_gb: float
    free_disk_gb: float
    internet_available: bool
    ncbi_reachable: bool
    storage_writable: bool
    detected_tools: Dict[str, Optional[str]] = field(default_factory=dict)

    def meets_minimum_requirements(self) -> bool:
        return self.free_disk_gb >= 1.0 and self.storage_writable


def normalize_platform() -> tuple[str, str]:
    sys_name = platform.system().lower()
    if sys_name.startswith("win"):
        plat = "windows"
    elif sys_name == "darwin":
        plat = "macos"
    else:
        plat = "linux"

    mach = platform.machine().lower()
    arch = "arm64" if mach in ("arm64", "aarch64") else "x64"
    return plat, arch


def get_total_ram_gb() -> float:
    try:
        import psutil  # type: ignore
        return round(psutil.virtual_memory().total / (1024 ** 3), 2)
    except Exception:
        pass
    try:
        if platform.system().lower() == "linux" and Path("/proc/meminfo").exists():
            for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                if line.startswith("MemTotal:"):
                    return round(int(line.split()[1]) / (1024 ** 2), 2)
        if platform.system().lower() == "darwin":
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], timeout=3).decode().strip()
            return round(int(out) / (1024 ** 3), 2)
        if platform.system().lower().startswith("win"):
            import ctypes
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(stat)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return round(stat.ullTotalPhys / (1024 ** 3), 2)
    except Exception:
        pass
    return 0.0


def get_free_disk_gb(target_dir: Path) -> float:
    try:
        probe_path = target_dir
        while not probe_path.exists() and probe_path.parent != probe_path:
            probe_path = probe_path.parent
        usage = shutil.disk_usage(probe_path)
        return round(usage.free / (1024 ** 3), 2)
    except OSError:
        return 0.0


def check_tcp_connectivity(host: str, port: int = 443, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def find_executable(name: str, extra_dirs: Optional[list[Path]] = None) -> Optional[str]:
    candidates = [name]
    if platform.system().lower().startswith("win") and not name.lower().endswith(".exe"):
        candidates.insert(0, f"{name}.exe")

    for d in (extra_dirs or []):
        for c in candidates:
            p = Path(d) / c
            if p.is_file():
                return str(p)
            sub = Path(d) / "bin" / c
            if sub.is_file():
                return str(sub)
    for c in candidates:
        found = shutil.which(c)
        if found:
            return found
    return None


def probe_system(storage_dir: Path, tools_dir: Path, check_network: bool = True) -> SystemReport:
    plat, arch = normalize_platform()
    extra = [tools_dir, tools_dir / "ncbi_datasets", tools_dir / "blast", tools_dir / "hmmer"]
    internet = check_tcp_connectivity("api.ncbi.nlm.nih.gov", 443) if check_network else False
    ncbi_ok = internet
    if check_network and not internet:
        internet = check_tcp_connectivity("1.1.1.1", 443)

    detected = {
        "ncbi_datasets": find_executable("datasets", extra),
        "blastp": find_executable("blastp", extra),
        "makeblastdb": find_executable("makeblastdb", extra),
        "hmmsearch": find_executable("hmmsearch", extra),
    }

    return SystemReport(
        os_name=platform.system(),
        os_version=platform.version(),
        os_release=platform.release(),
        architecture=platform.machine(),
        normalized_platform=plat,
        normalized_arch=arch,
        python_version=sys.version.split()[0],
        total_ram_gb=get_total_ram_gb(),
        free_disk_gb=get_free_disk_gb(storage_dir),
        internet_available=internet,
        ncbi_reachable=ncbi_ok,
        storage_writable=check_directory_writable(storage_dir),
        detected_tools=detected,
    )
