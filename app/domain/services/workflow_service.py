from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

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

    def _preferred_protein_accessions(self, asm: Assembly) -> List[str]:
        """Prefer RefSeq (GCF_) first because RefSeq assemblies carry curated protein.faa + WP_ IDs,
        then fall back to primary_accession and GenBank (GCA_)."""
        ordered: List[str] = []
        for acc in (asm.refseq_accession, asm.primary_accession, asm.genbank_accession):
            if acc and acc.strip() and acc.strip() not in ordered:
                ordered.append(acc.strip())
        return ordered

    def ensure_assembly_proteins(
        self,
        project_id: int,
        asm: Assembly,
        task_handle: Optional[TaskHandle] = None,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> int:
        """Ensures an assembly has indexed proteins in SQLite. If absent, checks local disk
        and then automatically downloads protein.faa from NCBI (trying RefSeq GCF_ fallback)."""
        assert asm.id is not None
        existing = self.repo.list_proteins(project_id, assembly_id=asm.id)
        if existing:
            return len(existing)

        dest_dir = Path(asm.local_dir) if asm.local_dir else (self.downloads_dir / f"project_{project_id}" / asm.primary_accession)
        local_faa = self._find_local_protein_fasta(dest_dir)
        if local_faa:
            if on_status:
                on_status(f"Indexing local proteins for {asm.primary_accession}...")
            return self.ingest_protein_fasta(project_id, asm, local_faa)

        dest_dir.mkdir(parents=True, exist_ok=True)
        candidates = self._preferred_protein_accessions(asm)
        last_err: Optional[Exception] = None

        for acc in candidates:
            if on_status:
                on_status(f"Downloading protein FASTA from NCBI for {acc}...")
            job = DownloadJob(
                project_id=project_id, assembly_id=asm.id, accession=acc,
                asset_type="protein_fasta", destination_path=str(dest_dir),
                status=DownloadStatus.DOWNLOADING,
            )
            self.repo.upsert_download_job(job)
            self.repo.update_assembly_status(asm.id, download_status=DownloadStatus.DOWNLOADING)
            try:
                prot_file, engine_used = self.ncbi.download_proteins(
                    acc, dest_dir, task_handle=task_handle
                )
                checksum = compute_sha256(prot_file)
                job.engine_used = engine_used
                job.status = DownloadStatus.COMPLETED
                job.checksum_actual = checksum
                job.destination_path = str(prot_file)
                self.repo.upsert_download_job(job)
                self.repo.update_assembly_status(
                    asm.id, download_status=DownloadStatus.COMPLETED, local_dir=str(dest_dir)
                )
                count = self.ingest_protein_fasta(project_id, asm, prot_file)
                if count > 0:
                    return count
                last_err = FileNotFoundError(f"Downloaded protein FASTA for {acc} was empty.")
            except Exception as exc:
                last_err = exc
                logger.warning("Protein FASTA download failed for %s (%s); checking fallback accession.", acc, exc)
                job.status = DownloadStatus.FAILED
                job.error_message = str(exc)
                self.repo.upsert_download_job(job)

        self.repo.update_assembly_status(asm.id, download_status=DownloadStatus.FAILED)
        raise FileNotFoundError(
            f"Protein FASTA could not be retrieved for {asm.primary_accession} "
            f"(tried: {', '.join(candidates)}). "
            f"Some unannotated GenBank (GCA_) assemblies have no protein FASTA on NCBI — try selecting a RefSeq (GCF_) assembly. "
            f"Last error: {last_err}"
        )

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
            target_acc = asm.refseq_accession or asm.primary_accession

            job = DownloadJob(
                project_id=project_id, assembly_id=asm.id, accession=target_acc,
                asset_type="assembly_package", destination_path=str(dest_dir),
                status=DownloadStatus.DOWNLOADING,
            )
            self.repo.upsert_download_job(job)
            self.repo.update_assembly_status(asm.id, download_status=DownloadStatus.DOWNLOADING)

            def _dl_prog(dp: DownloadProgress, i=idx, acc=target_acc):
                if on_progress and total > 0:
                    on_progress(((i + dp.percent / 100.0) / total) * 100.0, f"Downloading {acc}: {dp.percent:.1f}%")

            try:
                files, engine_used = self.ncbi.download_assembly(
                    target_acc, dest_dir, task_handle=task_handle, on_progress=_dl_prog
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
                logger.error("Download failed for %s: %s", target_acc, exc)
                job.status = DownloadStatus.FAILED
                job.error_message = str(exc)
                self.repo.upsert_download_job(job)
                self.repo.update_assembly_status(asm.id, download_status=DownloadStatus.FAILED)
                self.repo.log_error(stage="download", message=f"Genome download failed: {exc}",
                                    project_id=project_id, entity_ref=target_acc)
            if on_progress and total > 0:
                on_progress(((idx + 1) / total) * 100.0, f"Processed {idx + 1}/{total} assemblies")

        return {"total": total, "succeeded": succeeded, "failed": failed}

    def download_selected_wp_proteins(
        self,
        project_id: int,
        items: List[Dict[str, Optional[str]]],
        include_full_genome: bool = False,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[float, str], None]] = None,
    ) -> Dict[str, Any]:
        """Downloads protein FASTA (.faa), exact coding DNA (.fna via IPG), and optionally
        the full genome assembly for each selected WP_ / protein accession, logging every
        download in SQLite so 'Show in Folder' works from Downloads."""
        deduped: List[Dict[str, Optional[str]]] = []
        seen: set[str] = set()
        for it in items:
            acc = (it.get("wp_accession") or it.get("protein_accession") or "").strip()
            if acc and acc != "ANALYSIS_FAILED" and acc not in seen:
                seen.add(acc)
                deduped.append({
                    "accession": acc,
                    "assembly_accession": (it.get("assembly_accession") or "").strip() or None,
                    "assembly_id": it.get("assembly_id"),
                })

        total = len(deduped)
        succeeded = 0
        failed = 0
        saved_dirs: List[str] = []
        errors: List[str] = []
        asset_type = "wp_protein_and_genome" if include_full_genome else "wp_protein_and_gene"

        for idx, entry in enumerate(deduped):
            if task_handle:
                task_handle.wait_if_paused()
                if task_handle.is_cancelled():
                    break
            acc = entry["accession"] or ""
            pref_asm = entry["assembly_accession"]
            asm_id_val = int(entry["assembly_id"]) if entry.get("assembly_id") else None
            dest_dir = self.downloads_dir / f"project_{project_id}" / "wp_proteins" / acc

            if on_progress and total > 0:
                on_progress((idx / total) * 100.0, f"Fetching {acc} from NCBI API ({idx + 1}/{total})...")

            job = DownloadJob(
                project_id=project_id,
                assembly_id=asm_id_val,
                accession=acc,
                asset_type=asset_type,
                category="protein",
                destination_path=str(dest_dir),
                relative_path=f"downloads/project_{project_id}/wp_proteins/{acc}",
                engine_used="api",
                status=DownloadStatus.DOWNLOADING,
            )
            self.repo.upsert_download_job(job)

            try:
                res = self.ncbi.download_wp_protein_package(
                    protein_accession=acc,
                    dest_dir=dest_dir,
                    preferred_assembly=pref_asm,
                    include_full_genome=include_full_genome,
                    task_handle=task_handle,
                )
                prot_file = Path(res["files"]["protein_fasta"])
                job.status = DownloadStatus.COMPLETED
                job.checksum_actual = compute_sha256(prot_file) if prot_file.exists() else None
                job.destination_path = str(dest_dir)
                job.error_message = None
                self.repo.upsert_download_job(job)
                saved_dirs.append(str(dest_dir))
                succeeded += 1
            except Exception as exc:
                failed += 1
                errors.append(f"{acc}: {exc}")
                job.status = DownloadStatus.FAILED
                job.error_message = str(exc)
                self.repo.upsert_download_job(job)
                self.repo.log_error(
                    stage="wp_download",
                    message=str(exc),
                    project_id=project_id,
                    entity_ref=acc,
                )
            if on_progress and total > 0:
                on_progress(((idx + 1) / total) * 100.0, f"Processed {acc} ({idx + 1}/{total})")

        return {
            "total": total,
            "succeeded": succeeded,
            "failed": failed,
            "saved_dirs": saved_dirs,
            "errors": errors,
        }

    def download_assembly_formats(
        self,
        project_id: int,
        asm: Assembly,
        include_types: List[str],
        task_handle: Optional[TaskHandle] = None,
    ) -> Dict[str, Path]:
        assert asm.id is not None
        dest_dir = Path(asm.local_dir) if asm.local_dir else (self.downloads_dir / f"project_{project_id}" / asm.primary_accession)
        dest_dir.mkdir(parents=True, exist_ok=True)
        target_acc = asm.refseq_accession if asm.db_source == "RefSeq" and asm.refseq_accession else asm.primary_accession
        files, engine_used = self.ncbi.download_assembly(
            target_acc, dest_dir, include_types_override=include_types, task_handle=task_handle
        )
        self.repo.update_assembly_status(asm.id, download_status=DownloadStatus.COMPLETED, local_dir=str(dest_dir))
        self.repo.upsert_download_job(DownloadJob(
            project_id=project_id,
            assembly_id=asm.id,
            accession=target_acc,
            asset_type=",".join(include_types),
            category="genome",
            destination_path=str(dest_dir),
            relative_path=f"downloads/project_{project_id}/{asm.primary_accession}",
            engine_used=engine_used,
            status=DownloadStatus.COMPLETED,
        ))
        prot_file = files.get("protein_fasta")
        if prot_file and prot_file.exists():
            self.ingest_protein_fasta(project_id, asm, prot_file)
        self.repo.add_app_log(
            "INFO", "download", f"Downloaded formats [{', '.join(include_types)}] for {target_acc}", project_id=project_id
        )
        return files

    def ingest_protein_fasta(self, project_id: int, asm: Assembly, fasta_path: Path) -> int:
        assert asm.id is not None
        proteins = parse_protein_fasta(
            fasta_path=fasta_path, project_id=project_id, assembly_id=asm.id,
            organism_name=asm.organism_name, assembly_accession=asm.primary_accession,
            include_sequence=False,
        )
        return self.repo.bulk_upsert_proteins(proteins)

    def run_protein_analysis(
        self,
        project_id: int,
        enable_annotation: bool = True,
        enable_blastp: bool = False,
        enable_hmmer: bool = False,
        incremental: bool = True,
        assembly_ids: Optional[List[int]] = None,
        family_ids: Optional[List[int]] = None,
        auto_download_missing: bool = True,
        task_handle: Optional[TaskHandle] = None,
        on_progress: Optional[Callable[[float, str], None]] = None,
    ) -> AnalysisRun:
        all_families = self.repo.list_protein_families(project_id)
        if family_ids:
            fset = set(family_ids)
            families = [f for f in all_families if f.id in fset]
        else:
            families = all_families

        if not families:
            raise ValueError("No protein families selected. Enter at least one protein name to search.")

        assemblies = self.repo.list_assemblies(project_id)
        if assembly_ids is not None:
            aset = set(assembly_ids)
            assemblies = [a for a in assemblies if a.id in aset]
        elif incremental:
            assemblies = [a for a in assemblies if a.analysis_status != AnalysisStatus.COMPLETED]

        if not assemblies and assembly_ids is not None:
            raise ValueError("No assemblies selected for analysis.")

        methods = [
            m for m, flag in [("ANNOTATION", enable_annotation), ("BLASTP", enable_blastp), ("HMMER", enable_hmmer)]
            if flag
        ]
        if not methods:
            methods = ["ANNOTATION"]
            enable_annotation = True

        run = self.repo.create_analysis_run(
            AnalysisRun(
                project_id=project_id,
                status=AnalysisStatus.RUNNING,
                methods_enabled=methods,
                total_assemblies=len(assemblies),
                parameters={
                    "families": [f.name for f in families],
                    "auto_download_missing": auto_download_missing,
                },
            )
        )

        blast_runner = BlastpRunner(
            blastp_path=self.component_manager.get_executable_path("blast_plus"),
            makeblastdb_path=self._find_makeblastdb(),
        )
        hmmer_runner = HmmerRunner(hmmsearch_path=self.component_manager.get_executable_path("hmmer"))

        failure_reasons: List[str] = []
        active_family_ids = [f.id for f in families if f.id is not None]

        for idx, asm in enumerate(assemblies):
            if task_handle:
                task_handle.wait_if_paused()
                if task_handle.is_cancelled():
                    break
            assert asm.id is not None
            self.repo.update_assembly_status(asm.id, analysis_status=AnalysisStatus.RUNNING)
            base_pct = (idx / max(len(assemblies), 1)) * 100.0

            def _status(msg: str, bp=base_pct):
                if on_progress:
                    on_progress(bp, msg)

            try:
                proteins = self.repo.list_proteins(project_id, assembly_id=asm.id)
                if not proteins:
                    if auto_download_missing:
                        self.ensure_assembly_proteins(project_id, asm, task_handle=task_handle, on_status=_status)
                        proteins = self.repo.list_proteins(project_id, assembly_id=asm.id)
                    elif asm.local_dir:
                        faa = self._find_local_protein_fasta(Path(asm.local_dir))
                        if faa:
                            self.ingest_protein_fasta(project_id, asm, faa)
                            proteins = self.repo.list_proteins(project_id, assembly_id=asm.id)

                if not proteins:
                    raise FileNotFoundError(
                        f"No indexed proteins or protein FASTA available for {asm.primary_accession}. "
                        f"Download the genome first or enable Auto-Download."
                    )

                _status(f"Searching {len(families)} protein(s) across {len(proteins):,} proteins in {asm.primary_accession}...")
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

                # Clear stale ANALYSIS_FAILED rows and old matches for these families before saving fresh results
                self.repo.clear_assembly_matches(project_id, asm.id, family_ids=active_family_ids)
                synthesized = synthesize_evidence(raw_matches)
                self.repo.bulk_upsert_matches(synthesized)
                self.repo.update_assembly_status(asm.id, analysis_status=AnalysisStatus.COMPLETED)
                run.completed_assemblies += 1

                if on_progress:
                    on_progress(
                        ((idx + 1) / len(assemblies)) * 100.0,
                        f"Completed {asm.primary_accession}: {len(synthesized)} match(es) found.",
                    )

            except Exception as exc:
                logger.error("Analysis failed for %s: %s", asm.primary_accession, exc)
                run.failed_assemblies += 1
                failure_reasons.append(f"{asm.primary_accession}: {exc}")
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
                if on_progress:
                    on_progress(((idx + 1) / len(assemblies)) * 100.0, f"FAILED {asm.primary_accession}: {exc}")

        run.finished_at = utc_now_iso()
        if failure_reasons:
            run.error_message = "\n".join(failure_reasons)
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
