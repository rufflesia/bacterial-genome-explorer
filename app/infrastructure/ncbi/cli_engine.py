from __future__ import annotations

import json
import subprocess
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from app.core.task_manager import TaskHandle
from app.infrastructure.downloads.download_manager import DownloadProgress
from app.infrastructure.filesystem.atomic_io import atomic_write_json
from app.infrastructure.logging.logger import get_logger
from app.infrastructure.ncbi.base import NCBIDownloadEngine
from app.infrastructure.tools.system_probe import subprocess_no_window_kwargs

logger = get_logger("ncbi.cli_engine")


class NCBIDatasetsCLIEngine(NCBIDownloadEngine):
    engine_name = "cli"

    def __init__(
        self,
        datasets_binary_getter: Callable[[], Optional[str]],
        api_key_getter: Callable[[], str],
        timeout: int = 180,
    ) -> None:
        self._get_binary = datasets_binary_getter
        self._get_api_key = api_key_getter
        self.timeout = timeout

    def is_available(self) -> bool:
        exe = self._get_binary()
        if not exe or not Path(exe).is_file():
            return False
        try:
            res = subprocess.run([exe, "--version"], capture_output=True, timeout=10, check=False, **subprocess_no_window_kwargs())
            return res.returncode == 0
        except OSError:
            return False

    def _run_cmd(self, args: list[str]) -> subprocess.CompletedProcess:
        exe = self._get_binary()
        if not exe:
            raise FileNotFoundError("NCBI Datasets CLI binary not found.")
        cmd = [exe, *args]
        api_key = self._get_api_key()
        if api_key:
            cmd.extend(["--api-key", api_key])
        return subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout, check=False, **subprocess_no_window_kwargs())

    def _extract_ncbi_zip(self, zip_path: Path, dest_dir: Path) -> Dict[str, Path]:
        extracted: Dict[str, Path] = {}
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.namelist():
                if member.endswith("/") or ".." in member:
                    continue
                target_name = Path(member).name
                out_path = dest_dir / target_name
                with zf.open(member) as src, open(out_path, "wb") as dst:
                    dst.write(src.read())
                lower = target_name.lower()
                if lower.endswith("_genomic.fna") or lower.endswith(".fna"):
                    if "cds" in lower:
                        extracted["cds_fasta"] = out_path
                    elif "rna" in lower:
                        extracted["rna_fasta"] = out_path
                    else:
                        extracted["genomic_fasta"] = out_path
                elif lower.endswith("protein.faa") or lower.endswith(".faa"):
                    extracted["protein_fasta"] = out_path
                elif lower.endswith(".gff") or lower.endswith(".gff3"):
                    extracted["gff3"] = out_path
                elif lower.endswith(".gbff"):
                    extracted["gbff"] = out_path
                elif lower == "assembly_data_report.jsonl":
                    extracted["metadata"] = out_path
        return extracted

    def download_assembly(
        self, accession: str, dest_dir: Path, include_rna: bool = True,
        include_gff3: bool = True, include_gbff: bool = True,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> Dict[str, Path]:
        dest_dir.mkdir(parents=True, exist_ok=True)
        includes = ["genome", "protein", "cds"]
        if include_rna:
            includes.append("rna")
        if include_gff3:
            includes.append("gff3")
        if include_gbff:
            includes.append("gbff")
        zip_path = dest_dir / f"{accession}_datasets.zip"
        res = self._run_cmd(
            ["download", "genome", "accession", accession, "--include", ",".join(includes), "--filename", str(zip_path)]
        )
        if res.returncode != 0 or not zip_path.exists():
            raise RuntimeError(f"NCBI Datasets CLI download failed ({res.returncode}): {res.stderr.strip()}")
        if on_progress:
            sz = zip_path.stat().st_size
            on_progress(DownloadProgress(sz, sz, 0.0, 0.0, 100.0))
        return self._extract_ncbi_zip(zip_path, dest_dir)

    def download_proteins(
        self, accession: str, dest_dir: Path,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> Path:
        dest_dir.mkdir(parents=True, exist_ok=True)
        zip_path = dest_dir / f"{accession}_protein.zip"
        res = self._run_cmd(
            ["download", "genome", "accession", accession, "--include", "protein", "--filename", str(zip_path)]
        )
        if res.returncode != 0 or not zip_path.exists():
            raise RuntimeError(f"CLI protein download failed: {res.stderr.strip()}")
        files = self._extract_ncbi_zip(zip_path, dest_dir)
        if "protein_fasta" not in files:
            raise FileNotFoundError(f"No protein FASTA found in NCBI package for {accession}")
        return files["protein_fasta"]

    def download_cds(
        self, accession: str, dest_dir: Path,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> Path:
        dest_dir.mkdir(parents=True, exist_ok=True)
        zip_path = dest_dir / f"{accession}_cds.zip"
        res = self._run_cmd(
            ["download", "genome", "accession", accession, "--include", "cds", "--filename", str(zip_path)]
        )
        if res.returncode != 0 or not zip_path.exists():
            raise RuntimeError(f"CLI CDS download failed: {res.stderr.strip()}")
        files = self._extract_ncbi_zip(zip_path, dest_dir)
        if "cds_fasta" not in files:
            raise FileNotFoundError(f"No CDS FASTA found in NCBI package for {accession}")
        return files["cds_fasta"]

    def download_metadata(self, accession: str, dest_dir: Optional[Path] = None) -> Dict[str, Any]:
        res = self._run_cmd(["summary", "genome", "accession", accession])
        if res.returncode != 0:
            raise RuntimeError(f"CLI metadata query failed: {res.stderr.strip()}")
        data = json.loads(res.stdout)
        if dest_dir:
            dest_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_json(dest_dir / f"{accession}_metadata.json", data)
        return data
