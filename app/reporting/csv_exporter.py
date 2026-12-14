from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List

from app.analysis.domain_analysis import best_confidence
from app.domain.models.entities import MatchConfidence
from app.infrastructure.database.repository import DatabaseRepository


def _write_csv_utf8_sig(path: Path, headers: List[str], rows: List[List[Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)
    return path


def export_project_to_csv_bundle(
    repo: DatabaseRepository, project_id: int, output_dir: Path,
) -> Dict[str, Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    org_rows = repo.get_organism_summary_rows(project_id)
    families = repo.list_protein_families(project_id)
    matches = repo.list_protein_matches(project_id)
    wp_rows = repo.list_wp_accessions(project_id)
    validations = repo.list_validation_results(project_id)
    errors = repo.list_errors(project_id)

    match_map = defaultdict(list)
    asm_lookup = {r["assembly_id"]: r for r in org_rows}
    for m in matches:
        match_map[(m.assembly_id, m.family_name)].append(m)

    sum_headers = [
        "Organism", "Taxonomy_ID", "Assembly", "Genome_Size",
        "Total_Proteins", "Total_WP_IDs", "Download_Status", "Analysis_Status",
    ]
    for fam in families:
        p = fam.name.replace(" ", "_")
        sum_headers.extend([f"{p}_Present", f"{p}_Count", f"{p}_WP_IDs", f"{p}_Confidence", f"{p}_Method"])

    sum_data = []
    for r in org_rows:
        row = [
            r["organism"], r["taxonomy_id"], r["assembly"], r["genome_size"] or 0,
            r["total_proteins"], r["total_wp_ids"], r["download_status"], r["analysis_status"],
        ]
        for fam in families:
            hits = match_map.get((r["assembly_id"], fam.name), [])
            wps = sorted({h.wp_accession for h in hits if h.wp_accession})
            conf = best_confidence([h.confidence for h in hits]).value if hits else MatchConfidence.NO_MATCH.value
            methods = sorted({h.match_method.value for h in hits})
            row.extend(["YES" if hits else "NO", len(hits), "; ".join(wps), conf, ", ".join(methods)])
        sum_data.append(row)

    return {
        "summary": _write_csv_utf8_sig(output_dir / "Summary.csv", sum_headers, sum_data),
        "protein_details": _write_csv_utf8_sig(
            output_dir / "Protein_Details.csv",
            [
                "Organism", "Assembly", "Protein_Family", "Protein_Name", "Accession",
                "WP_Accession", "Gene", "Length", "Match_Method", "Identity", "Coverage",
                "E_Value", "Domain_Hit", "Confidence", "Notes",
            ],
            [
                [
                    asm_lookup.get(m.assembly_id, {}).get("organism", ""),
                    asm_lookup.get(m.assembly_id, {}).get("assembly", ""),
                    m.family_name, m.protein_name, m.protein_accession, m.wp_accession or "",
                    m.gene_name or "", m.protein_length, m.match_method.value, m.identity,
                    m.coverage, m.evalue, m.domain_hit or "", m.confidence.value, m.notes,
                ]
                for m in matches
            ],
        ),
        "all_wp_ids": _write_csv_utf8_sig(
            output_dir / "All_WP_IDs.csv",
            ["Organism", "Assembly", "WP_Accession", "Protein_Name", "Gene_Name"],
            [
                [w.get("organism_name", ""), w.get("assembly_accession", ""),
                 w.get("wp_accession", ""), w.get("protein_name", ""), w.get("gene_name") or ""]
                for w in wp_rows
            ],
        ),
        "validation": _write_csv_utf8_sig(
            output_dir / "Validation.csv",
            ["User_Input", "NCBI_Organism_Name", "Taxonomy_ID", "Accession", "Is_Match", "Mismatch_Type", "Details"],
            [
                [v.user_input, v.ncbi_organism_name or "", v.taxonomy_id, v.accession or "",
                 "MATCH" if v.is_match else "MISMATCH", v.mismatch_type or "", v.details]
                for v in validations
            ],
        ),
        "errors": _write_csv_utf8_sig(
            output_dir / "Errors.csv",
            ["Timestamp", "Stage", "Entity", "Error_Type", "Message", "Details"],
            [
                [e.get("created_at", ""), e.get("stage", ""), e.get("entity_ref", ""),
                 e.get("error_type", ""), e.get("message", ""), e.get("details", "")]
                for e in errors
            ],
        ),
    }
