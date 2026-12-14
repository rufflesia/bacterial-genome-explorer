from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, List, Optional

from app.analysis.blast import BlastpRunner
from app.analysis.domain_analysis import synthesize_evidence
from app.analysis.fasta_parser import parse_protein_fasta
from app.analysis.hmm import HmmerRunner
from app.analysis.protein_search import search_proteins_by_annotation
from app.core.task_manager import TaskHandle
from app.domain.models.entities import (
    AnalysisRun, AnalysisStatus, Assembly, DownloadJob, DownloadStatus,
    MatchConfidence, MatchMethod, ProteinMatch, utc_now_iso,
)
from app.infrastructure.database.repository import DatabaseRepository
from app.infrastructure.downloads.download_manager import DownloadProgress
from app.infrastructure.filesystem.atomic_io import compute_sha256
from app.infrastructure.logging.logger import get_logger
from app.infrastructure.ncbi.manager import NCBIManager
from app.infrastructure.tools.component_manager import ComponentManager

logger = get_logger("services.workflow")


class WorkflowService:
    def __init__(
        self, repo: DatabaseRepository, ncbi: NCBIManager,
        component_manager: ComponentManager, downloads_dir: Path,
    ) -> None:
        self.repo = repo
        self.ncbi = ncbi
        self.component_manager = component_manager
        self.downloads_dir = Path(downloads_dir)

    def download_project_assemblies(
        self, project_id: int, assembly_ids: Optional[List[int]] = None,
        incremental: bool = True, task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[float, str], None]] = None,
    ) -> Dict[str, int]:
        assemblies = self.repo.list_assemblies(project_id)
        if assembly_ids is not None:
            id_set = set(assembly_ids)
            assemblies = [a for a in assemblies if a.id in id_set]
        if incremental:
            assemblies = [a for a in assemblies if a.download_status != DownloadStatus.COMPLETED]

        total = len(assemblies)
        succeeded = 0
        failed = 0

        for idx, asm in enumerate(assemblies):
            if task_handle:
                task_handle.wait_if_paused()
                if task_handle.is_cancelled():
                    break
            assert asm.id is not None
            dest_dir = self.downloads_dir / f"project_{project_id}" / asm.primary_accession
            dest_dir.mkdir(parents=True, exist_ok=True)

            job = DownloadJob(
                project_id=project_id, assembly_id=asm.id, accession=asm.primary_accession,
                asset_type="assembly_package", destination_path=str(dest_dir),
                status=DownloadStatus.DOWNLOADING,
            )
            self.repo.upsert_download_job(job)
            self.repo.update_assembly_status(asm.id, download_status=DownloadStatus.DOWNLOADING)

            def _dl_prog(dp: DownloadProgress, i=idx, acc=asm.primary_accession):
                if on_progress and total > 0:
                    on_progress(((i + dp.percent / 100.0) / total) * 100.0, f"Downloading {acc}: {dp.percent:.1f}%")

            try:
                files, engine_used = self.ncbi.download_assembly(
                    asm.primary_accession, dest_dir, task_handle=task_handle, on_progress=_dl_prog
                )
                prot_file = files.get("protein_fasta")
                checksum = compute_sha256(prot_file) if (prot_file and prot_file.exists()) else None
                job.engine_used = engine_used
                job.status = DownloadStatus.COMPLETED
                job.checksum_actual = checksum
                self.repo.upsert_download_job(job)
                self.repo.update_assembly_status(
                    asm.id, download_status=DownloadStatus.COMPLETED, local_dir=str(dest_dir)
                )
                if prot_file and prot_file.exists():
                    self.ingest_protein_fasta(project_id, asm, prot_file)
                succeeded += 1
            except InterruptedError:
                job.status = DownloadStatus.PAUSED
                self.repo.upsert_download_job(job)
                self.repo.update_assembly_status(asm.id, download_status=DownloadStatus.PAUSED)
                break
            except Exception as exc:
                failed += 1
                logger.error("Download failed for %s: %s", asm.primary_accession, exc)
                job.status = DownloadStatus.FAILED
                job.error_message = str(exc)
                self.repo.upsert_download_job(job)
                self.repo.update_assembly_status(asm.id, download_status=DownloadStatus.FAILED)
                self.repo.log_error(stage="download", message=f"Genome download failed: {exc}",
                                    project_id=project_id, entity_ref=asm.primary_accession)
            if on_progress and total > 0:
                on_progress(((idx + 1) / total) * 100.0, f"Processed {idx + 1}/{total} assemblies")

        return {"total": total, "succeeded": succeeded, "failed": failed}

    def ingest_protein_fasta(self, project_id: int, asm: Assembly, fasta_path: Path) -> int:
        assert asm.id is not None
        proteins = parse_protein_fasta(
            fasta_path=fasta_path, project_id=project_id, assembly_id=asm.id,
            organism_name=asm.organism_name, assembly_accession=asm.primary_accession,
            include_sequence=False,
        )
        return self.repo.bulk_upsert_proteins(proteins)

    def run_protein_analysis(
        self, project_id: int, enable_annotation: bool = True, enable_blastp: bool = False,
        enable_hmmer: bool = False, incremental: bool = True,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[float, str], None]] = None,
    ) -> AnalysisRun:
        families = self.repo.list_protein_families(project_id)
        if not families:
            raise ValueError("No protein families defined in this project.")

        assemblies = self.repo.list_assemblies(project_id)
        if incremental:
            assemblies = [a for a in assemblies if a.analysis_status != AnalysisStatus.COMPLETED]

        methods = [m for m, flag in [("ANNOTATION", enable_annotation), ("BLASTP", enable_blastp), ("HMMER", enable_hmmer)] if flag]
        run = self.repo.create_analysis_run(
            AnalysisRun(project_id=project_id, status=AnalysisStatus.RUNNING,
                        methods_enabled=methods, total_assemblies=len(assemblies))
        )

        blast_runner = BlastpRunner(
            blastp_path=self.component_manager.get_executable_path("blast_plus"),
            makeblastdb_path=self._find_makeblastdb(),
        )
        hmmer_runner = HmmerRunner(hmmsearch_path=self.component_manager.get_executable_path("hmmer"))

        for idx, asm in enumerate(assemblies):
            if task_handle:
                task_handle.wait_if_paused()
                if task_handle.is_cancelled():
                    break
            assert asm.id is not None
            self.repo.update_assembly_status(asm.id, analysis_status=AnalysisStatus.RUNNING)
            try:
                proteins = self.repo.list_proteins(project_id, assembly_id=asm.id)
                if not proteins and asm.local_dir:
                    faa = self._find_local_protein_fasta(Path(asm.local_dir))
                    if faa:
                        self.ingest_protein_fasta(project_id, asm, faa)
                        proteins = self.repo.list_proteins(project_id, assembly_id=asm.id)
                if not proteins:
                    raise FileNotFoundError(f"No indexed proteins or protein FASTA available for {asm.primary_accession}")

                proteins_by_acc = {p.protein_accession: p for p in proteins}
                fasta_path = Path(proteins[0].sequence_file) if proteins[0].sequence_file else None
                raw_matches: List[ProteinMatch] = []

                for fam in families:
                    if enable_annotation:
                        raw_matches.extend(search_proteins_by_annotation(proteins, fam, analysis_run_id=run.id))
                    if enable_blastp and fam.reference_fasta and fasta_path and fasta_path.exists():
                        if blast_runner.is_available():
                            raw_matches.extend(blast_runner.run_blastp(
                                Path(fam.reference_fasta), fasta_path, fam, proteins_by_acc, run.id
                            ))
                        else:
                            self.repo.log_error("analysis_blastp", "BLAST+ requested but not installed; skipped.",
                                                project_id=project_id, entity_ref=asm.primary_accession, error_type="WARNING")
                    if enable_hmmer and fam.hmm_profile_path and fasta_path and fasta_path.exists():
                        if hmmer_runner.is_available():
                            raw_matches.extend(hmmer_runner.run_hmmsearch(
                                Path(fam.hmm_profile_path), fasta_path, fam, proteins_by_acc, run.id
                            ))
                        else:
                            self.repo.log_error("analysis_hmmer", "HMMER requested but not installed; skipped.",
                                                project_id=project_id, entity_ref=asm.primary_accession, error_type="WARNING")

                synthesized = synthesize_evidence(raw_matches)
                self.repo.bulk_upsert_matches(synthesized)
                self.repo.update_assembly_status(asm.id, analysis_status=AnalysisStatus.COMPLETED)
                run.completed_assemblies += 1
            except Exception as exc:
                logger.error("Analysis failed for %s: %s", asm.primary_accession, exc)
                run.failed_assemblies += 1
                self.repo.update_assembly_status(asm.id, analysis_status=AnalysisStatus.FAILED)
                self.repo.log_error(stage="analysis", message=str(exc), project_id=project_id, entity_ref=asm.primary_accession)
                for fam in families:
                    self.repo.bulk_upsert_matches([
                        ProteinMatch(
                            project_id=project_id, analysis_run_id=run.id, assembly_id=asm.id,
                            family_id=fam.id or 0, family_name=fam.name, protein_accession="ANALYSIS_FAILED",
                            match_method=MatchMethod.ANNOTATION, confidence=MatchConfidence.ANALYSIS_FAILED, notes=str(exc),
                        )
                    ])
            if on_progress and assemblies:
                on_progress(((idx + 1) / len(assemblies)) * 100.0, f"Analyzed {asm.primary_accession}")

        run.finished_at = utc_now_iso()
        run.status = (
            AnalysisStatus.COMPLETED if run.failed_assemblies == 0
            else (AnalysisStatus.PARTIAL if run.completed_assemblies > 0 else AnalysisStatus.FAILED)
        )
        self.repo.update_analysis_run(run)
        return run

    def _find_local_protein_fasta(self, local_dir: Path) -> Optional[Path]:
        if not local_dir.exists():
            return None
        for pattern in ("*protein*.faa*", "*.faa", "*.faa.gz"):
            found = list(local_dir.glob(pattern))
            if found:
                return found[0]
        return None

    def _find_makeblastdb(self) -> Optional[str]:
        blastp = self.component_manager.get_executable_path("blast_plus")
        if not blastp:
            return None
        p = Path(blastp)
        cand = p.parent / ("makeblastdb.exe" if p.name.endswith(".exe") else "makeblastdb")
        return str(cand) if cand.is_file() else None
