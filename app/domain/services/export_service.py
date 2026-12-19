from __future__ import annotations

import json
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.analysis.fasta_parser import iter_fasta_records
from app.core.config import APP_VERSION
from app.domain.models.entities import Assembly, DownloadJob, DownloadStatus, utc_now_iso
from app.infrastructure.database.repository import DatabaseRepository


INVALID_FILENAME_RE = re.compile(r'[\\/:*?"<>|\s]+')


def sanitize_filename(name: str, max_len: int = 40) -> str:
    clean = INVALID_FILENAME_RE.sub("_", (name or "project").strip()).strip("_.")
    if not clean:
        clean = "project"
    return clean[:max_len]


def _unique_path(base_path: Path) -> Path:
    if not base_path.exists():
        return base_path
    stem = base_path.stem
    suffix = base_path.suffix
    parent = base_path.parent
    counter = 1
    while True:
        candidate = parent / f"{stem}_({counter}){suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def _collect_assembly_files(asm: Assembly) -> List[Path]:
    if not asm.local_dir:
        return []
    d = Path(asm.local_dir)
    if not d.exists():
        return []
    exts = (".fna", ".faa", ".fasta", ".fa", ".gff", ".gff3", ".gbff", ".jsonl", ".txt")
    found = [p for p in sorted(d.iterdir()) if p.is_file() and p.name.lower().endswith(exts)]
    return found


def _is_fasta_file(path: Path) -> bool:
    return path.name.lower().endswith((".fna", ".faa", ".fasta", ".fa"))


def _format_compatible(src: Path, target_format: str) -> tuple[bool, str]:
    fmt = target_format.lower().lstrip(".")
    if fmt in ("original", "all", ""):
        return True, src.suffix.lstrip(".") or "txt"
    if fmt == "txt":
        return True, "txt"
    if fmt in ("fasta", "fna", "faa"):
        if not _is_fasta_file(src):
            return False, f"Skipped '{src.name}': non-sequence file cannot be converted to .{fmt}."
        if fmt == "faa" and src.name.lower().endswith(".fna"):
            return False, f"Skipped '{src.name}': nucleotide FASTA cannot be exported as protein .faa."
        if fmt == "fna" and src.name.lower().endswith(".faa"):
            return False, f"Skipped '{src.name}': protein FASTA cannot be exported as nucleotide .fna."
        return True, fmt
    if fmt in ("gff3", "gff"):
        if src.name.lower().endswith((".gff", ".gff3")):
            return True, "gff3"
        return False, f"Skipped '{src.name}': not a GFF3 file."
    if fmt == "gbff":
        if src.name.lower().endswith(".gbff"):
            return True, "gbff"
        return False, f"Skipped '{src.name}': not a GBFF file."
    return True, fmt


def _write_phylogeny_fasta(src: Path, dst: Path, asm: Assembly) -> None:
    short_org = sanitize_filename(asm.organism_name or asm.primary_accession, max_len=24)
    lines: List[str] = []
    for rec_id, desc, seq in iter_fasta_records(src):
        clean_desc = sanitize_filename(desc[len(rec_id):].strip() if desc.startswith(rec_id) else desc, max_len=36)
        lines.append(f">{rec_id}|{asm.primary_accession}|{short_org}|{clean_desc}\n")
        for i in range(0, len(seq), 80):
            lines.append(seq[i:i + 80] + "\n")
    dst.write_text("".join(lines), encoding="utf-8")


@dataclass
class ExportOutcome:
    output_path: str
    exported_count: int
    version_used: int
    warnings: List[str] = field(default_factory=list)
    files_written: List[str] = field(default_factory=list)


class ExportService:
    def __init__(self, repo: DatabaseRepository, data_dir: Path) -> None:
        self.repo = repo
        self.data_dir = Path(data_dir)

    def _to_relative(self, path: Path) -> Optional[str]:
        try:
            return str(path.resolve().relative_to(self.data_dir.resolve()))
        except Exception:
            return None

    def _build_manifest(self, project_id: int, assemblies: List[Assembly], version: int, target_format: str) -> Dict[str, Any]:
        proj = self.repo.get_project(project_id)
        families = self.repo.list_protein_families(project_id)
        return {
            "application": "Bacterial Genome Explorer",
            "app_version": APP_VERSION,
            "exported_at": utc_now_iso(),
            "project_name": proj.name if proj else f"project_{project_id}",
            "creator": proj.creator if proj else "",
            "export_version": f"v{version}",
            "target_format": target_format,
            "assemblies": [
                {
                    "accession": a.primary_accession,
                    "db_source": a.db_source,
                    "organism": a.organism_name,
                    "taxonomy_id": a.taxonomy_id,
                    "accessed_at": a.accessed_at,
                }
                for a in assemblies
            ],
            "protein_families": [
                {
                    "name": f.name,
                    "synonyms": f.synonyms,
                    "evalue_threshold": f.evalue_threshold,
                    "identity_threshold": f.identity_threshold,
                    "coverage_threshold": f.coverage_threshold,
                }
                for f in families
            ],
        }

    def export_project_files(
        self,
        project_id: int,
        assembly_ids: List[int],
        destination_dir: Path,
        as_zip: bool = True,
        target_format: str = "original",
        phylogeny_headers: bool = False,
    ) -> ExportOutcome:
        proj = self.repo.get_project(project_id)
        if not proj:
            raise ValueError(f"Project {project_id} not found.")

        all_asms = self.repo.list_assemblies(project_id)
        id_set = set(assembly_ids)
        selected = [a for a in all_asms if a.id in id_set]
        if not selected:
            raise ValueError("Select at least one genome to export.")

        destination_dir = Path(destination_dir)
        destination_dir.mkdir(parents=True, exist_ok=True)
        ver = self.repo.increment_project_export_version(project_id)
        proj_slug = sanitize_filename(proj.name, max_len=32)

        warnings: List[str] = []
        manifest = self._build_manifest(project_id, selected, ver, target_format)

        stage_dir = destination_dir / f".stage_{proj_slug}_v{ver}"
        if stage_dir.exists():
            shutil.rmtree(stage_dir)
        stage_dir.mkdir(parents=True, exist_ok=True)

        written_stage_files: List[Path] = []
        used_names: set[str] = set()

        try:
            for asm in selected:
                files = _collect_assembly_files(asm)
                if not files:
                    warnings.append(f"No downloaded files found on disk for {asm.primary_accession}.")
                    continue
                org_short = sanitize_filename(asm.organism_name or asm.primary_accession, max_len=24)
                for src in files:
                    ok, out_ext_or_msg = _format_compatible(src, target_format)
                    if not ok:
                        warnings.append(out_ext_or_msg)
                        continue

                    out_ext = out_ext_or_msg
                    role_tag = sanitize_filename(src.stem, max_len=24)
                    base_name = f"{proj_slug}_v{ver}_{asm.primary_accession}_{org_short}_{role_tag}.{out_ext}"
                    candidate_name = base_name
                    c_idx = 1
                    while candidate_name.lower() in used_names:
                        candidate_name = f"{proj_slug}_v{ver}_{asm.primary_accession}_{org_short}_{role_tag}_{c_idx}.{out_ext}"
                        c_idx += 1
                    used_names.add(candidate_name.lower())

                    dst_file = stage_dir / candidate_name
                    if phylogeny_headers and _is_fasta_file(src) and out_ext in ("fasta", "faa", "fna", "txt"):
                        _write_phylogeny_fasta(src, dst_file, asm)
                    else:
                        shutil.copy2(src, dst_file)
                    written_stage_files.append(dst_file)

            manifest_file = stage_dir / "analysis_manifest.json"
            manifest_file.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

            if as_zip:
                zip_target = _unique_path(destination_dir / f"{proj_slug}_v{ver}.zip")
                with zipfile.ZipFile(zip_target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    zf.write(manifest_file, arcname="analysis_manifest.json")
                    for f in written_stage_files:
                        zf.write(f, arcname=f.name)
                final_output = zip_target
                written_paths = [str(zip_target)]
            else:
                out_folder = _unique_path(destination_dir / f"{proj_slug}_v{ver}")
                out_folder.mkdir(parents=True, exist_ok=True)
                shutil.copy2(manifest_file, out_folder / "analysis_manifest.json")
                written_paths = []
                for f in written_stage_files:
                    target_f = _unique_path(out_folder / f.name)
                    shutil.copy2(f, target_f)
                    written_paths.append(str(target_f))
                final_output = out_folder

            # Record export in downloads table (category='export')
            self.repo.upsert_download_job(DownloadJob(
                project_id=project_id,
                accession=f"{proj_slug}_v{ver}",
                asset_type="project_export_zip" if as_zip else "project_export_folder",
                category="export",
                destination_path=str(final_output),
                relative_path=self._to_relative(final_output),
                engine_used="export",
                status=DownloadStatus.COMPLETED,
                total_bytes=final_output.stat().st_size if final_output.is_file() else sum(Path(p).stat().st_size for p in written_paths if Path(p).is_file()),
            ))
            self.repo.add_app_log(
                "INFO",
                "export",
                f"Exported {len(written_stage_files)} file(s) ({target_format}) to {final_output}",
                project_id=project_id,
            )
            return ExportOutcome(
                output_path=str(final_output),
                exported_count=len(written_stage_files),
                version_used=ver,
                warnings=warnings,
                files_written=written_paths,
            )
        finally:
            shutil.rmtree(stage_dir, ignore_errors=True)
