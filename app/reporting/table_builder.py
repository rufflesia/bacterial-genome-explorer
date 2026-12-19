from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Tuple

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.infrastructure.database.repository import DatabaseRepository


@dataclass
class TableBuilderConfig:
    assembly_ids: List[int] = field(default_factory=list)
    family_names: List[str] = field(default_factory=list)

    # Toggleable genome metadata columns (multi-genome mode)
    include_ncbi_id: bool = True
    include_db_source: bool = True
    include_organism: bool = True
    include_taxid: bool = False
    include_level: bool = True
    include_genome_size: bool = False
    include_access_date: bool = False

    # Protein display options
    protein_value_mode: str = "wp_accession"   # wp_accession | protein_name | both | presence
    multi_protein_mode: str = "separate"       # separate | copies_slash


def build_custom_table(
    repo: DatabaseRepository,
    project_id: int,
    cfg: TableBuilderConfig,
) -> Tuple[str, List[str], List[List[Any]]]:
    """Builds a custom table dynamically adapted to Single-Genome vs Multi-Genome selection.
    Returns (mode_label, headers, rows)."""
    all_asms = repo.list_assemblies(project_id)
    selected_asms = [a for a in all_asms if a.id in set(cfg.assembly_ids)] if cfg.assembly_ids else all_asms
    if not selected_asms:
        return "empty", [], []

    selected_ids = [a.id for a in selected_asms if a.id is not None]
    all_matches = repo.list_protein_matches(project_id, assembly_ids=selected_ids)
    all_families = repo.list_protein_families(project_id)
    chosen_fams = cfg.family_names if cfg.family_names else [f.name for f in all_families]

    # Single-Genome Mode: rows are proteins/matches inside that genome
    if len(selected_asms) == 1:
        asm = selected_asms[0]
        headers: List[str] = []
        if cfg.include_ncbi_id:
            headers.append("NCBI_Accession")
        if cfg.include_organism:
            headers.append("Organism")
        headers.extend(["Protein_Family", "Protein_Name", "WP_Accession", "Gene", "Length", "Hypothetical", "Method", "Confidence"])

        filtered = [m for m in all_matches if (not chosen_fams or m.family_name in chosen_fams)]
        rows: List[List[Any]] = []
        for m in filtered:
            row: List[Any] = []
            if cfg.include_ncbi_id:
                row.append(asm.primary_accession)
            if cfg.include_organism:
                row.append(asm.organism_name)
            row.extend([
                m.family_name,
                m.protein_name,
                m.wp_accession or m.protein_accession,
                m.gene_name or "",
                m.protein_length,
                "YES" if m.is_hypothetical else "NO",
                m.match_method.value,
                m.confidence.value,
            ])
            rows.append(row)
        return "single_genome", headers, rows

    # Multi-Genome Mode: rows are genomes, protein results placed beside each genome row
    headers = []
    if cfg.include_organism:
        headers.append("Organism")
    if cfg.include_ncbi_id:
        headers.append("NCBI_ID")
    if cfg.include_db_source:
        headers.append("Database")
    if cfg.include_taxid:
        headers.append("Taxonomy_ID")
    if cfg.include_level:
        headers.append("Assembly_Level")
    if cfg.include_genome_size:
        headers.append("Genome_Size")
    if cfg.include_access_date:
        headers.append("Access_Date")

    by_asm_fam: Dict[tuple[int, str], list] = defaultdict(list)
    for m in all_matches:
        if m.protein_accession != "ANALYSIS_FAILED":
            by_asm_fam[(m.assembly_id, m.family_name)].append(m)

    def _fmt_hit(m) -> str:
        wp = m.wp_accession or m.protein_accession
        if cfg.protein_value_mode == "protein_name":
            return m.protein_name or wp
        if cfg.protein_value_mode == "both":
            return f"{m.protein_name} [{wp}]"
        return wp

    if cfg.multi_protein_mode == "copies_slash":
        headers.extend(["Total_Copies", "Matched_Proteins_WP"])
        for fam in chosen_fams:
            headers.extend([f"{fam}_Copies", f"{fam}_WP_IDs"])
    else:
        for fam in chosen_fams:
            headers.append(fam)

    rows = []
    for asm in selected_asms:
        assert asm.id is not None
        row = []
        if cfg.include_organism:
            row.append(asm.organism_name or asm.primary_accession)
        if cfg.include_ncbi_id:
            row.append(asm.primary_accession)
        if cfg.include_db_source:
            row.append(asm.db_source)
        if cfg.include_taxid:
            row.append(asm.taxonomy_id or "")
        if cfg.include_level:
            row.append(asm.assembly_level or "")
        if cfg.include_genome_size:
            row.append(asm.genome_size or 0)
        if cfg.include_access_date:
            row.append((asm.accessed_at or "")[:10])

        if cfg.multi_protein_mode == "copies_slash":
            all_vals: List[str] = []
            per_fam_cells: List[Any] = []
            total_copies = 0
            for fam in chosen_fams:
                hits = by_asm_fam.get((asm.id, fam), [])
                vals = [_fmt_hit(h) for h in hits]
                total_copies += len(vals)
                all_vals.extend(vals)
                per_fam_cells.extend([len(vals), " / ".join(vals) if vals else "-"])
            row.extend([total_copies, " / ".join(all_vals) if all_vals else "-"])
            row.extend(per_fam_cells)
        else:
            for fam in chosen_fams:
                hits = by_asm_fam.get((asm.id, fam), [])
                if cfg.protein_value_mode == "presence":
                    row.append("YES" if hits else "NO")
                else:
                    vals = [_fmt_hit(h) for h in hits]
                    row.append(" / ".join(vals) if vals else "-")
        rows.append(row)

    return "multi_genome", headers, rows


def export_custom_table_csv(headers: List[str], rows: List[List[Any]], output_path: Path) -> Path:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        w.writerows(rows)
    return output_path


def export_custom_table_excel(headers: List[str], rows: List[List[Any]], output_path: Path, title: str = "Custom_Table") -> Path:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title[:31]
    ws.append(headers)
    for r in rows:
        ws.append(r)

    hdr_fill = PatternFill("solid", fgColor="1E3A5F")
    hdr_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    zebra = PatternFill("solid", fgColor="F4F7FA")
    border = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )
    ws.freeze_panes = "A2"
    if ws.max_column >= 1 and ws.max_row >= 1:
        ws.auto_filter.ref = f"A1:{get_column_letter(ws.max_column)}{ws.max_row}"
    for c in range(1, ws.max_column + 1):
        cell = ws.cell(row=1, column=c)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border
    for r_i in range(2, ws.max_row + 1):
        for c_i in range(1, ws.max_column + 1):
            cell = ws.cell(row=r_i, column=c_i)
            if r_i % 2 == 0:
                cell.fill = zebra
            cell.font = Font(name="Calibri", size=10)
            cell.border = border
    for c_i in range(1, ws.max_column + 1):
        letter = get_column_letter(c_i)
        max_len = max((len(str(ws.cell(row=r, column=c_i).value or "")) for r in range(1, min(ws.max_row + 1, 500))), default=10)
        ws.column_dimensions[letter].width = max(12, min(45, max_len + 4))

    wb.save(output_path)
    return output_path
