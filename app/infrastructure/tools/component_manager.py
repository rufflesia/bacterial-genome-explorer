from __future__ import annotations

import re
import shutil
import ssl
import stat
import subprocess
import tarfile
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional
from urllib.parse import urlparse

from app.core.task_manager import TaskHandle
from app.domain.models.entities import ComponentRecord, ComponentStatus, utc_now_iso
from app.infrastructure.database.repository import DatabaseRepository
from app.infrastructure.downloads.download_manager import (
    DownloadProgress,
    DownloadVerificationError,
    ResumableDownloader,
)
from app.infrastructure.filesystem.atomic_io import compute_sha256, verify_sha256
from app.infrastructure.logging.logger import get_logger
from app.infrastructure.tools.system_probe import (
    find_executable,
    normalize_platform,
    subprocess_no_window_kwargs,
)

logger = get_logger("component_manager")

TRUSTED_DOMAINS = (
    "ftp.ncbi.nlm.nih.gov",
    "api.ncbi.nlm.nih.gov",
    "www.ncbi.nlm.nih.gov",
    "eddylab.org",
    "www.ebi.ac.uk",
)


class SecurityError(RuntimeError):
    pass


def _safe_rmtree(path: Path, retries: int = 6, delay: float = 0.25) -> None:
    if not path.exists():
        return
    for attempt in range(retries):
        try:
            shutil.rmtree(path)
            return
        except PermissionError:
            if attempt == retries - 1:
                raise
            time.sleep(delay * (attempt + 1))


def _safe_move(src: Path, dst: Path, retries: int = 6, delay: float = 0.25) -> None:
    for attempt in range(retries):
        try:
            shutil.move(str(src), str(dst))
            return
        except PermissionError:
            if attempt == retries - 1:
                raise
            time.sleep(delay * (attempt + 1))


@dataclass
class ComponentDefinition:
    name: str
    display_name: str
    required: bool
    version: str
    description: str
    urls_by_target: Dict[str, str]
    sha256_by_target: Dict[str, Optional[str]]
    signature_note: str
    executable_name: Optional[str] = None
    verify_args: tuple[str, ...] = ("--version",)


def build_official_catalog() -> Dict[str, ComponentDefinition]:
    return {
        "app_runtime": ComponentDefinition(
            name="app_runtime", display_name="Application Runtime (Python + PySide6)",
            required=True, version="1.0.0", description="Bundled desktop runtime.",
            urls_by_target={}, sha256_by_target={}, signature_note="Bundled with application package",
        ),
        "ncbi_connector": ComponentDefinition(
            name="ncbi_connector", display_name="NCBI API & E-utilities Connector",
            required=True, version="2.0", description="Built-in HTTPS client for NCBI Datasets v2 & E-utilities.",
            urls_by_target={}, sha256_by_target={}, signature_note="Built-in verified Python module",
        ),
        "biopython": ComponentDefinition(
            name="biopython", display_name="Biopython / FASTA Parser",
            required=True, version="1.84+", description="Sequence parser with pure-Python fallback.",
            urls_by_target={}, sha256_by_target={}, signature_note="Bundled Python dependency",
        ),
        "sqlite_engine": ComponentDefinition(
            name="sqlite_engine", display_name="SQLite Database Engine",
            required=True, version="3.x", description="Embedded relational storage with WAL mode.",
            urls_by_target={}, sha256_by_target={}, signature_note="Python standard library sqlite3",
        ),
        "ncbi_datasets": ComponentDefinition(
            name="ncbi_datasets", display_name="NCBI Datasets CLI",
            required=False, version="latest",
            description="Official NCBI command-line tool for fast genome retrieval.",
            urls_by_target={
                "windows_x64": "https://ftp.ncbi.nlm.nih.gov/pub/datasets/command-line/v2/win64/datasets.exe",
                "macos_x64": "https://ftp.ncbi.nlm.nih.gov/pub/datasets/command-line/v2/mac/datasets",
                "macos_arm64": "https://ftp.ncbi.nlm.nih.gov/pub/datasets/command-line/v2/mac/datasets",
                "linux_x64": "https://ftp.ncbi.nlm.nih.gov/pub/datasets/command-line/v2/linux-amd64/datasets",
                "linux_arm64": "https://ftp.ncbi.nlm.nih.gov/pub/datasets/command-line/v2/linux-arm64/datasets",
            },
            sha256_by_target={},
            signature_note="Official NCBI FTP release (https://www.ncbi.nlm.nih.gov/datasets/docs/v2/download-and-install/)",
            executable_name="datasets",
            verify_args=("--version",),
        ),
        "blast_plus": ComponentDefinition(
            name="blast_plus", display_name="NCBI BLAST+",
            required=False, version="2.16.0+",
            description="Local protein sequence homology alignment (blastp, makeblastdb).",
            urls_by_target={
                "windows_x64": "https://ftp.ncbi.nlm.nih.gov/blast/executables/blast+/2.16.0/ncbi-blast-2.16.0+-x64-win64.tar.gz",
                "macos_x64": "https://ftp.ncbi.nlm.nih.gov/blast/executables/blast+/2.16.0/ncbi-blast-2.16.0+-x64-macosx.tar.gz",
                "macos_arm64": "https://ftp.ncbi.nlm.nih.gov/blast/executables/blast+/2.16.0/ncbi-blast-2.16.0+-aarch64-macosx.tar.gz",
                "linux_x64": "https://ftp.ncbi.nlm.nih.gov/blast/executables/blast+/2.16.0/ncbi-blast-2.16.0+-x64-linux.tar.gz",
                "linux_arm64": "https://ftp.ncbi.nlm.nih.gov/blast/executables/blast+/2.16.0/ncbi-blast-2.16.0+-aarch64-linux.tar.gz",
            },
            sha256_by_target={},
            signature_note="Official NCBI BLAST+ FTP archive",
            executable_name="blastp",
            verify_args=("-version",),
        ),
        "hmmer": ComponentDefinition(
            name="hmmer", display_name="HMMER (3.4)",
            required=False, version="3.4",
            description="Profile HMM domain search (hmmsearch) — Linux/macOS native.",
            urls_by_target={
                "linux_x64": "http://eddylab.org/software/hmmer/hmmer-3.4.tar.gz",
                "macos_x64": "http://eddylab.org/software/hmmer/hmmer-3.4.tar.gz",
                "macos_arm64": "http://eddylab.org/software/hmmer/hmmer-3.4.tar.gz",
            },
            sha256_by_target={},
            signature_note="Official EddyLab HMMER release (POSIX; use WSL2/Conda on Windows)",
            executable_name="hmmsearch",
            verify_args=("-h",),
        ),
        "cdd_access": ComponentDefinition(
            name="cdd_access", display_name="NCBI Conserved Domain Database (CDD) API",
            required=False, version="web-api", description="Remote CDD domain lookup via NCBI web service.",
            urls_by_target={}, sha256_by_target={}, signature_note="HTTPS NCBI CDD endpoint",
        ),
        "interproscan": ComponentDefinition(
            name="interproscan", display_name="EBI InterProScan REST API",
            required=False, version="5.x-rest", description="Remote domain annotation via EBI REST service.",
            urls_by_target={}, sha256_by_target={}, signature_note="Official EBI REST service",
        ),
    }


BLAST_SUFFIX_BY_TARGET = {
    "windows_x64": "-x64-win64.tar.gz",
    "macos_x64": "-x64-macosx.tar.gz",
    "macos_arm64": "-aarch64-macosx.tar.gz",
    "linux_x64": "-x64-linux.tar.gz",
    "linux_arm64": "-aarch64-linux.tar.gz",
}


class ComponentManager:
    def __init__(
        self,
        tools_dir: Path,
        repo: DatabaseRepository,
        downloader: Optional[ResumableDownloader] = None,
    ) -> None:
        self.repo = repo
        self.downloader = downloader or ResumableDownloader()
        self.catalog = build_official_catalog()
        self.platform_name, self.arch = normalize_platform()
        self.target_key = f"{self.platform_name}_{self.arch}"
        self.set_tools_dir(Path(tools_dir))

    def set_tools_dir(self, tools_dir: Path) -> None:
        self.tools_dir = Path(tools_dir)
        self.tools_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir = self.tools_dir / "_backups"
        self.backups_dir.mkdir(parents=True, exist_ok=True)

    def is_supported_on_current_platform(self, component_name: str) -> bool:
        defn = self.catalog.get(component_name)
        if not defn:
            return False
        if defn.required or component_name in ("cdd_access", "interproscan"):
            return True
        return bool(defn.urls_by_target.get(self.target_key))

    def is_url_trusted(self, url: str) -> bool:
        if not url:
            return False
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        return parsed.scheme in ("https", "http") and any(
            host == d or host.endswith("." + d) for d in TRUSTED_DOMAINS
        )

    def _resolve_download_url(self, component_name: str) -> str:
        defn = self.catalog[component_name]
        fallback_url = defn.urls_by_target.get(self.target_key, "")
        if component_name == "blast_plus":
            suffix = BLAST_SUFFIX_BY_TARGET.get(self.target_key)
            if suffix:
                latest_url = self._discover_latest_blast_url(suffix)
                if latest_url and self.is_url_trusted(latest_url):
                    return latest_url
        return fallback_url

    def _discover_latest_blast_url(self, suffix: str) -> Optional[str]:
        base = "https://ftp.ncbi.nlm.nih.gov/blast/executables/blast+/LATEST/"
        try:
            ctx = ssl.create_default_context()
            req = urllib.request.Request(base, headers={"User-Agent": "BacterialGenomeExplorer/1.0"})
            with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
            pattern = re.compile(rf'href="(ncbi-blast-[0-9.]+\+{re.escape(suffix)})"')
            m = pattern.search(html)
            if m:
                return base + m.group(1)
        except Exception:
            pass
        return None

    def refresh_inventory(self, verify_exec: bool = True) -> List[ComponentRecord]:
        records: List[ComponentRecord] = []
        existing_map = {r.name: r for r in self.repo.list_tool_installations()}

        for name, defn in self.catalog.items():
            url = defn.urls_by_target.get(self.target_key, "")
            expected_sha = defn.sha256_by_target.get(self.target_key)
            prev = existing_map.get(name)

            if defn.required or name in ("cdd_access", "interproscan"):
                status = ComponentStatus.VERIFIED
                install_path = "built-in"
                sha = prev.sha256 if prev else None
            else:
                exe = self.get_executable_path(name)
                if exe and Path(exe).is_file():
                    sha = (prev.sha256 if (prev and not verify_exec and prev.install_path == exe and prev.sha256) else compute_sha256(Path(exe)))
                    if expected_sha and sha.lower() != expected_sha.lower():
                        status = ComponentStatus.CORRUPTED
                    elif not verify_exec and prev and prev.install_path == exe and prev.status == ComponentStatus.VERIFIED:
                        status = ComponentStatus.VERIFIED
                    elif verify_exec and self._verify_binary_runnable(Path(exe), defn.verify_args):
                        status = ComponentStatus.VERIFIED
                    else:
                        status = ComponentStatus.INSTALLED
                    install_path = exe
                else:
                    status = ComponentStatus.NOT_INSTALLED
                    install_path = None
                    sha = None

            rec = ComponentRecord(
                name=name, version=defn.version, platform=self.platform_name, architecture=self.arch,
                required=defn.required, download_url=url, sha256=sha or expected_sha,
                signature_info=defn.signature_note, install_path=install_path,
                status=status, last_checked=utc_now_iso(),
                backup_path=prev.backup_path if prev else None,
            )
            self.repo.upsert_tool_installation(rec)
            records.append(rec)
        return records

    def get_executable_path(self, component_name: str) -> Optional[str]:
        defn = self.catalog.get(component_name)
        if not defn or not defn.executable_name:
            return None
        comp_dir = self.tools_dir / component_name
        search_dirs = [comp_dir, comp_dir / "bin"]
        if comp_dir.exists():
            for child in comp_dir.iterdir():
                if child.is_dir():
                    search_dirs.append(child)
                    search_dirs.append(child / "bin")
        return find_executable(defn.executable_name, search_dirs)

    def _verify_binary_runnable(self, binary_path: Path, args: tuple[str, ...]) -> bool:
        for attempt in range(3):
            try:
                proc = subprocess.run(
                    [str(binary_path), *args],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=15,
                    check=False,
                    **subprocess_no_window_kwargs(),
                )
                return proc.returncode in (0, 1)
            except PermissionError:
                if attempt < 2:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                return False
            except OSError:
                return False
        return False

    def _check_macos_signature(self, binary_path: Path) -> str:
        if self.platform_name != "macos":
            return "N/A (non-macOS)"
        try:
            proc = subprocess.run(
                ["codesign", "-dv", str(binary_path)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False,
            )
            out = (proc.stderr or proc.stdout).decode("utf-8", errors="ignore").strip()
            return out[:200] if out else "Unsigned or ad-hoc binary"
        except Exception as exc:
            return f"codesign check unavailable: {exc}"

    def install_component(
        self,
        component_name: str,
        expected_sha256: Optional[str] = None,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> ComponentRecord:
        if component_name not in self.catalog:
            raise ValueError(f"Unknown component: {component_name}")
        defn = self.catalog[component_name]
        url = self._resolve_download_url(component_name)
        if not url:
            raise RuntimeError(
                f"{defn.display_name} does not provide an automated prebuilt binary for this platform ({self.target_key})."
            )
        if not self.is_url_trusted(url):
            raise SecurityError(f"Refusing download from untrusted URL: {url}")

        sha_to_check = expected_sha256 or defn.sha256_by_target.get(self.target_key)
        comp_dir = self.tools_dir / component_name
        backup_dir = self._create_backup(component_name, comp_dir)

        staging_dir = self.tools_dir / f".staging_{component_name}"
        _safe_rmtree(staging_dir)
        staging_dir.mkdir(parents=True, exist_ok=True)

        filename = url.rstrip("/").split("/")[-1]
        download_target = staging_dir / filename

        try:
            downloaded_file, actual_sha = self.downloader.download_file(
                url=url, destination=download_target, expected_sha256=sha_to_check,
                task_handle=task_handle, on_progress=on_progress,
            )

            if sha_to_check and not verify_sha256(downloaded_file, sha_to_check):
                downloaded_file.unlink(missing_ok=True)
                raise DownloadVerificationError(f"Checksum verification failed for {component_name}")

            install_target_dir = staging_dir / "unpacked"
            install_target_dir.mkdir(parents=True, exist_ok=True)

            if filename.endswith(".tar.gz") or filename.endswith(".tgz"):
                with tarfile.open(downloaded_file, "r:gz") as tf:
                    self._safe_extract_tar(tf, install_target_dir)
            elif filename.endswith(".zip"):
                with zipfile.ZipFile(downloaded_file, "r") as zf:
                    self._safe_extract_zip(zf, install_target_dir)
            else:
                dest_bin = install_target_dir / filename
                _safe_move(downloaded_file, dest_bin)
                if self.platform_name != "windows":
                    dest_bin.chmod(dest_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

            _safe_rmtree(comp_dir)
            _safe_move(install_target_dir, comp_dir)
            _safe_rmtree(staging_dir)

            exe = self.get_executable_path(component_name)
            if exe and self.platform_name != "windows":
                p = Path(exe)
                p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

            sig_info = defn.signature_note
            if exe and self.platform_name == "macos":
                sig_info = f"{sig_info} | {self._check_macos_signature(Path(exe))}"

            verified = bool(exe and self._verify_binary_runnable(Path(exe), defn.verify_args))
            rec = ComponentRecord(
                name=component_name, version=defn.version, platform=self.platform_name,
                architecture=self.arch, required=defn.required, download_url=url,
                sha256=actual_sha, signature_info=sig_info, install_path=exe,
                status=ComponentStatus.VERIFIED if verified else ComponentStatus.INSTALLED,
                last_checked=utc_now_iso(), backup_path=str(backup_dir) if backup_dir else None,
            )
            self.repo.upsert_tool_installation(rec)
            return rec

        except Exception as exc:
            logger.error("Component installation failed for %s: %s", component_name, exc)
            try:
                _safe_rmtree(staging_dir)
            except Exception:
                pass
            if backup_dir and backup_dir.exists():
                self.rollback_component(component_name, backup_dir)
            rec = ComponentRecord(
                name=component_name, version=defn.version, platform=self.platform_name,
                architecture=self.arch, required=defn.required, download_url=url,
                sha256=sha_to_check, signature_info=defn.signature_note, install_path=None,
                status=ComponentStatus.FAILED, last_checked=utc_now_iso(),
                backup_path=str(backup_dir) if backup_dir else None,
            )
            self.repo.upsert_tool_installation(rec)
            raise

    def _create_backup(self, component_name: str, comp_dir: Path) -> Optional[Path]:
        if not comp_dir.exists():
            return None
        backup_dir = self.backups_dir / f"{component_name}_prev"
        _safe_rmtree(backup_dir)
        shutil.copytree(comp_dir, backup_dir)
        return backup_dir

    def rollback_component(self, component_name: str, backup_dir: Optional[Path] = None) -> bool:
        bdir = backup_dir or (self.backups_dir / f"{component_name}_prev")
        if not bdir.exists():
            return False
        comp_dir = self.tools_dir / component_name
        _safe_rmtree(comp_dir)
        shutil.copytree(bdir, comp_dir)
        self.refresh_inventory()
        return True

    def _safe_extract_tar(self, tf: tarfile.TarFile, dest: Path) -> None:
        dest_resolved = dest.resolve()
        for member in tf.getmembers():
            target = (dest / member.name).resolve()
            if not target.is_relative_to(dest_resolved):
                raise SecurityError(f"Blocked path traversal in tar archive: {member.name}")
        tf.extractall(path=dest)

    def _safe_extract_zip(self, zf: zipfile.ZipFile, dest: Path) -> None:
        dest_resolved = dest.resolve()
        for name in zf.namelist():
            target = (dest / name).resolve()
            if not target.is_relative_to(dest_resolved):
                raise SecurityError(f"Blocked path traversal in zip archive: {name}")
        zf.extractall(path=dest)
