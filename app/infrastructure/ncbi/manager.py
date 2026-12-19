from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core.task_manager import TaskHandle
from app.domain.models.entities import DownloadEngineMode, ValidationResult
from app.infrastructure.downloads.download_manager import DownloadProgress
from app.infrastructure.logging.logger import get_logger
from app.infrastructure.ncbi.api_engine import NCBIAPIEngine
from app.infrastructure.ncbi.base import NCBIDownloadEngine
from app.infrastructure.ncbi.cli_engine import NCBIDatasetsCLIEngine

logger = get_logger("ncbi.manager")


def _normalize_org_name(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (name or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


class NCBIManager:
    def __init__(
        self,
        cli_engine: NCBIDatasetsCLIEngine,
        api_engine: NCBIAPIEngine,
        mode_getter: Callable[[], DownloadEngineMode],
    ) -> None:
        self.cli_engine = cli_engine
        self.api_engine = api_engine
        self._get_mode = mode_getter

    def select_engine(self) -> NCBIDownloadEngine:
        mode = self._get_mode()
        if mode == DownloadEngineMode.CLI:
            if self.cli_engine.is_available():
                return self.cli_engine
            logger.warning("CLI mode requested, but NCBI Datasets CLI is unavailable; falling back to API engine.")
            return self.api_engine
        if mode == DownloadEngineMode.API:
            return self.api_engine
        if self.cli_engine.is_available():
            return self.cli_engine
        return self.api_engine

    def search_assemblies(
        self,
        query: str,
        limit: int = 25,
        assembly_source: Optional[str] = None,
        assembly_level: Optional[str] = None,
        reference_only: bool = False,
        annotated_only: bool = False,
    ) -> List[Dict[str, Any]]:
        return self.api_engine.search_assemblies(
            query,
            limit=limit,
            assembly_source=assembly_source,
            assembly_level=assembly_level,
            reference_only=reference_only,
            annotated_only=annotated_only,
        )

    def search_assemblies_batch(self, accessions: List[str]) -> List[Dict[str, Any]]:
        return self.api_engine.search_assemblies_batch(accessions)

    def search_proteins_remote(self, query: str, limit: int = 25) -> List[Dict[str, Any]]:
        return self.api_engine.search_proteins_remote(query, limit=limit)

    def get_download_summary(self, accession: str) -> Dict[str, Any]:
        return self.api_engine.get_download_summary(accession)

    def get_annotation_report(self, accession: str, search_text: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        return self.api_engine.get_annotation_report(accession, search_text=search_text, limit=limit)

    def download_assembly(
        self,
        accession: str,
        dest_dir: Path,
        include_types_override: Optional[List[str]] = None,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> Tuple[Dict[str, Path], str]:
        if include_types_override:
            files = self.api_engine.download_assembly(
                accession,
                dest_dir,
                include_types_override=include_types_override,
                task_handle=task_handle,
                on_progress=on_progress,
            )
            return files, self.api_engine.engine_name

        engine = self.select_engine()
        try:
            files = engine.download_assembly(accession, dest_dir, task_handle=task_handle, on_progress=on_progress)
            return files, engine.engine_name
        except Exception as exc:
            if engine.engine_name == "cli":
                logger.warning("CLI download failed for %s (%s). Falling back to API engine.", accession, exc)
                files = self.api_engine.download_assembly(
                    accession, dest_dir, task_handle=task_handle, on_progress=on_progress
                )
                return files, self.api_engine.engine_name
            raise

    def download_proteins(
        self,
        accession: str,
        dest_dir: Path,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> Tuple[Path, str]:
        engine = self.select_engine()
        try:
            path = engine.download_proteins(accession, dest_dir, task_handle=task_handle, on_progress=on_progress)
            return path, engine.engine_name
        except Exception as exc:
            if engine.engine_name == "cli":
                path = self.api_engine.download_proteins(
                    accession, dest_dir, task_handle=task_handle, on_progress=on_progress
                )
                return path, self.api_engine.engine_name
            raise

    def download_wp_protein_package(
        self,
        protein_accession: str,
        dest_dir: Path,
        preferred_assembly: Optional[str] = None,
        include_full_genome: bool = False,
        task_handle: Optional[TaskHandle] = None,
    ) -> Dict[str, Any]:
        return self.api_engine.download_wp_protein_and_gene(
            protein_accession=protein_accession,
            dest_dir=dest_dir,
            preferred_assembly=preferred_assembly,
            include_full_genome=include_full_genome,
            task_handle=task_handle,
        )

    def validate_organism_match(
        self, project_id: int, user_input: str, assembly_record: Dict[str, Any],
        organism_id: Optional[int] = None, assembly_id: Optional[int] = None,
        synonyms: Optional[List[str]] = None,
    ) -> ValidationResult:
        ncbi_name = assembly_record.get("organism_name") or ""
        tax_id = assembly_record.get("taxonomy_id")
        accession = assembly_record.get("primary_accession")

        u_norm = _normalize_org_name(user_input)
        n_norm = _normalize_org_name(ncbi_name)

        if user_input.strip().upper().startswith(("GCA_", "GCF_")):
            acc_match = user_input.strip().upper() in {
                (assembly_record.get("primary_accession") or "").upper(),
                (assembly_record.get("genbank_accession") or "").upper(),
                (assembly_record.get("refseq_accession") or "").upper(),
            }
            return ValidationResult(
                project_id=project_id, organism_id=organism_id, assembly_id=assembly_id,
                user_input=user_input, ncbi_organism_name=ncbi_name, taxonomy_id=tax_id,
                accession=accession, is_match=acc_match,
                mismatch_type=None if acc_match else "ACCESSION_MISMATCH",
                details="Accession verified against NCBI metadata" if acc_match else f"Expected {user_input}, got {accession}",
            )

        candidates = [n_norm] + [_normalize_org_name(s) for s in (synonyms or [])]
        strain = _normalize_org_name(assembly_record.get("strain") or "")

        if any(u_norm == c or (u_norm and u_norm in c) or (c and c in u_norm) for c in candidates if c):
            is_match = True
            mismatch_type = None
            details = f"Matched NCBI organism '{ncbi_name}'" + (f" (strain {strain})" if strain else "")
        else:
            u_tokens = u_norm.split()[:2]
            n_tokens = n_norm.split()[:2]
            if len(u_tokens) >= 2 and u_tokens == n_tokens:
                is_match = True
                mismatch_type = None
                details = f"Species-level match with strain variance: user='{user_input}', NCBI='{ncbi_name}'"
            else:
                is_match = False
                mismatch_type = "ORGANISM_NAME_MISMATCH"
                details = f"User input '{user_input}' differs from NCBI official name '{ncbi_name}'"

        return ValidationResult(
            project_id=project_id, organism_id=organism_id, assembly_id=assembly_id,
            user_input=user_input, ncbi_organism_name=ncbi_name, taxonomy_id=tax_id,
            accession=accession, is_match=is_match, mismatch_type=mismatch_type, details=details,
        )
