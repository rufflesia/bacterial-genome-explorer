from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import pandas as pd

from app.domain.models.entities import Assembly, Organism
from app.infrastructure.database.repository import DatabaseRepository
from app.infrastructure.ncbi.manager import NCBIManager


class OrganismService:
    def __init__(self, repo: DatabaseRepository, ncbi: NCBIManager) -> None:
        self.repo = repo
        self.ncbi = ncbi

    def search_candidates(self, query: str, limit: int = 25) -> List[Dict[str, Any]]:
        return self.ncbi.search_assemblies(query, limit=limit)

    def register_organism_with_assembly(
        self, project_id: int, user_input: str, assembly_record: Dict[str, Any],
        synonyms: Optional[List[str]] = None,
    ) -> Tuple[Organism, Assembly]:
        org = Organism(
            project_id=project_id, user_input=user_input.strip(),
            official_name=assembly_record.get("organism_name") or user_input.strip(),
            taxonomy_id=assembly_record.get("taxonomy_id"),
            strain=assembly_record.get("strain"),
            synonyms=synonyms or [], validation_status="VERIFIED",
        )
        org = self.repo.upsert_organism(org)

        asm = Assembly(
            project_id=project_id, organism_id=org.id or 0,
            genbank_accession=assembly_record.get("genbank_accession"),
            refseq_accession=assembly_record.get("refseq_accession"),
            primary_accession=assembly_record["primary_accession"],
            organism_name=assembly_record.get("organism_name") or org.official_name or user_input,
            taxonomy_id=assembly_record.get("taxonomy_id"),
            assembly_level=assembly_record.get("assembly_level"),
            assembly_status=assembly_record.get("assembly_status"),
            genome_size=assembly_record.get("genome_size"),
            submitter=assembly_record.get("submitter"),
            release_date=assembly_record.get("release_date"),
            metadata_json=assembly_record.get("raw", {}),
        )
        asm = self.repo.upsert_assembly(asm)

        vr = self.ncbi.validate_organism_match(
            project_id=project_id, user_input=user_input, assembly_record=assembly_record,
            organism_id=org.id, assembly_id=asm.id, synonyms=synonyms,
        )
        self.repo.add_validation_result(vr)
        if not vr.is_match:
            org.validation_status = "MISMATCH"
            self.repo.upsert_organism(org)
        return org, asm

    def parse_batch_file(self, file_path: Path) -> List[Dict[str, str]]:
        file_path = Path(file_path)
        rows: List[Dict[str, str]] = []
        if file_path.suffix.lower() in (".xlsx", ".xls"):
            df = pd.read_excel(file_path, dtype=str).fillna("")
            for _, r in df.iterrows():
                org_name = str(r.get("organism_name", "")).strip()
                acc = str(r.get("assembly_accession", "")).strip()
                if org_name or acc:
                    rows.append({"organism_name": org_name, "assembly_accession": acc})
        else:
            with open(file_path, "r", encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    org_name = (r.get("organism_name") or "").strip()
                    acc = (r.get("assembly_accession") or "").strip()
                    if org_name or acc:
                        rows.append({"organism_name": org_name, "assembly_accession": acc})
        return rows

    def import_batch(self, project_id: int, file_path: Path, auto_select_first: bool = True) -> Dict[str, Any]:
        entries = self.parse_batch_file(file_path)
        imported = 0
        ambiguous: List[Dict[str, Any]] = []
        failed: List[Dict[str, str]] = []

        for entry in entries:
            acc = entry["assembly_accession"]
            name = entry["organism_name"]
            query = acc or name
            user_input = name or acc
            try:
                candidates = self.search_candidates(query, limit=10)
                if not candidates:
                    self.repo.log_error("organism_import", f"No NCBI assembly found for '{query}'",
                                        project_id=project_id, entity_ref=query)
                    failed.append({"input": query, "reason": "No assembly found on NCBI"})
                    continue
                if len(candidates) > 1 and not acc and not auto_select_first:
                    ambiguous.append({"user_input": user_input, "candidates": candidates})
                    continue
                self.register_organism_with_assembly(project_id, user_input, candidates[0])
                imported += 1
            except Exception as exc:
                self.repo.log_error("organism_import", f"Import error for '{query}': {exc}",
                                    project_id=project_id, entity_ref=query)
                failed.append({"input": query, "reason": str(exc)})
        return {"imported": imported, "ambiguous": ambiguous, "failed": failed}
