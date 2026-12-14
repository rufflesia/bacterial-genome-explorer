from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List

import openpyxl
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.analysis.domain_analysis import best_confidence
from app.domain.models.entities import MatchConfidence
from app.infrastructure.database.repository import DatabaseRepository


HEADER_FILL = PatternFill("solid", fgColor="1E3A5F")
HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
ZEBRA_FILL = PatternFill("solid", fgColor="F4F7FA")
TOTAL_FILL = PatternFill("solid", fgColor="E2E8F0")
THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)


def _style_sheet(ws, freeze_cell: str = "A2") -> None:
    ws.freeze_panes = freeze_cell
    if ws.max_row >= 1 and ws.max_column >= 1:
        ws.auto_filter.ref = f"A1:{get_column_letter(ws.max_column)}{ws.max_row}"

    for col_idx in range(1, ws.max_column + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER
    ws.row_dimensions[1].height = 25

    for row_idx in range(2, ws.max_row + 1):
        is_zebra = (row_idx % 2 == 0)
        for col_idx in range(1, ws.max_column + 1):
            c = ws.cell(row=row_idx, column=col_idx)
            if is_zebra:
                c.fill = ZEBRA_FILL
            c.font = Font(name="Calibri", size=10)
            c.border = THIN_BORDER
            c.alignment = Alignment(vertical="center")

    for col_idx in range(1, ws.max_column + 1):
        letter = get_column_letter(col_idx)
        max_len = 0
        for row_idx in range(1, min(ws.max_row + 1, 500)):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None and not str(val).startswith("="):
                max_len = max(max_len, len(str(val)))
        ws.column_dimensions[letter].width = max(13, min(42, max_len + 4))


def _apply_confidence_formatting(ws, col_idx: int, end_row: int) -> None:
    if end_row < 2:
        return
    letter = get_column_letter(col_idx)
    rng = f"{letter}2:{letter}{end_row}"
    styles = [
        ("CONFIRMED", "C6EFCE", "006100"),
        ("HIGH_CONFIDENCE", "D9EAD3", "274E13"),
        ("POSSIBLE", "FFEB9C", "9C6500"),
        ("ANNOTATION_ONLY", "FCE4D6", "833C0C"),
        ("ANALYSIS_FAILED", "FFC7CE", "9C0006"),
    ]
    for label, bg, fg in styles:
        ws.conditional_formatting.add(
            rng,
            CellIsRule(
                operator="equal",
                formula=[f'"{label}"'],
                fill=PatternFill("solid", fgColor=bg),
                font=Font(color=fg, bold=True),
            ),
        )


def export_project_to_excel(
    repo: DatabaseRepository,
    project_id: int,
    output_path: Path,
) -> Path:
    """Exports Bacterial_Genome_Analysis.xlsx directly from SQLite with dynamic protein
    family columns, Excel formulas, conditional formatting, and a summary chart.
    Amino acid sequences are intentionally NOT embedded in Excel."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    org_rows = repo.get_organism_summary_rows(project_id)
    families = repo.list_protein_families(project_id)
    matches = repo.list_protein_matches(project_id)
    wp_rows = repo.list_wp_accessions(project_id)
    validations = repo.list_validation_results(project_id)
    errors = repo.list_errors(project_id)
    metrics = repo.get_dashboard_metrics(project_id)

    match_map: Dict[tuple[int, str], list] = defaultdict(list)
    asm_lookup = {r["assembly_id"]: r for r in org_rows}
    for m in matches:
        match_map[(m.assembly_id, m.family_name)].append(m)

    # 1. Summary Sheet
    ws_sum = wb.create_sheet("Summary")
    sum_headers = [
        "Organism", "Taxonomy_ID", "Assembly", "GenBank_Accession", "RefSeq_Accession",
        "Assembly_Level", "Genome_Size", "Total_Proteins", "Total_WP_IDs",
        "Download_Status", "Analysis_Status",
    ]
    conf_col_indices: List[int] = []
    count_col_indices: List[int] = []
    for fam in families:
        prefix = fam.name.replace(" ", "_")
        sum_headers.extend([
            f"{prefix}_Present", f"{prefix}_Count", f"{prefix}_WP_IDs",
            f"{prefix}_Confidence", f"{prefix}_Method",
        ])
        count_col_indices.append(len(sum_headers) - 3)
        conf_col_indices.append(len(sum_headers) - 1)

    ws_sum.append(sum_headers)
    for r in org_rows:
        row_vals: List[Any] = [
            r["organism"], r["taxonomy_id"], r["assembly"],
            r["genbank_accession"] or "", r["refseq_accession"] or "",
            r["assembly_level"] or "", r["genome_size"] or 0,
            r["total_proteins"], r["total_wp_ids"],
            r["download_status"], r["analysis_status"],
        ]
        for fam in families:
            hits = match_map.get((r["assembly_id"], fam.name), [])
            present = "YES" if hits else "NO"
            wps = sorted({h.wp_accession for h in hits if h.wp_accession})
            conf = best_confidence([h.confidence for h in hits]).value if hits else MatchConfidence.NO_MATCH.value
            methods = sorted({h.match_method.value for h in hits})
            row_vals.extend([present, len(hits), "; ".join(wps), conf, ", ".join(methods)])
        ws_sum.append(row_vals)

    data_end_row = ws_sum.max_row
    if data_end_row >= 2:
        # Totals row using dynamic Excel SUM formulas
        tot_row_idx = data_end_row + 1
        ws_sum.cell(row=tot_row_idx, column=1, value="TOTAL")
        for col_i in [7, 8, 9, *count_col_indices]:
            col_l = get_column_letter(col_i)
            ws_sum.cell(row=tot_row_idx, column=col_i, value=f"=SUM({col_l}2:{col_l}{data_end_row})")
        _style_sheet(ws_sum)
        for col_i in range(1, ws_sum.max_column + 1):
            c = ws_sum.cell(row=tot_row_idx, column=col_i)
            c.fill = TOTAL_FILL
            c.font = Font(name="Calibri", size=10, bold=True)
        for row_i in range(2, tot_row_idx + 1):
            ws_sum.cell(row=row_i, column=7).number_format = "#,##0"
            ws_sum.cell(row=row_i, column=8).number_format = "#,##0"
            ws_sum.cell(row=row_i, column=9).number_format = "#,##0"
        for c_idx in conf_col_indices:
            _apply_confidence_formatting(ws_sum, c_idx, data_end_row)
    else:
        _style_sheet(ws_sum)

    # 2. Protein_Details Sheet
    ws_prot = wb.create_sheet("Protein_Details")
    ws_prot.append([
        "Organism", "Assembly", "Protein_Family", "Protein_Name", "Accession",
        "WP_Accession", "Gene", "Length", "Match_Method", "Identity_%",
        "Coverage_%", "E_Value", "Domain_Hit", "Confidence", "Notes",
    ])
    for m in matches:
        asm_info = asm_lookup.get(m.assembly_id, {})
        ws_prot.append([
            asm_info.get("organism", ""), asm_info.get("assembly", ""), m.family_name,
            m.protein_name, m.protein_accession, m.wp_accession or "", m.gene_name or "",
            m.protein_length, m.match_method.value, m.identity, m.coverage, m.evalue,
            m.domain_hit or "", m.confidence.value, m.notes,
        ])
    _style_sheet(ws_prot)
    for row_i in range(2, ws_prot.max_row + 1):
        ws_prot.cell(row=row_i, column=10).number_format = "0.0"
        ws_prot.cell(row=row_i, column=11).number_format = "0.0"
        ws_prot.cell(row=row_i, column=12).number_format = "0.00E+00"
    _apply_confidence_formatting(ws_prot, 14, ws_prot.max_row)

    # 3. All_WP_IDs Sheet
    ws_wp = wb.create_sheet("All_WP_IDs")
    ws_wp.append(["Organism", "Assembly", "WP_Accession", "Protein_Name", "Gene_Name"])
    for w in wp_rows:
        ws_wp.append([
            w.get("organism_name", ""), w.get("assembly_accession", ""),
            w.get("wp_accession", ""), w.get("protein_name", ""), w.get("gene_name") or "",
        ])
    _style_sheet(ws_wp)

    # 4. Validation Sheet
    ws_val = wb.create_sheet("Validation")
    ws_val.append([
        "User_Input", "NCBI_Organism_Name", "Taxonomy_ID", "Accession",
        "Is_Match", "Mismatch_Type", "Details", "Checked_At",
    ])
    for v in validations:
        ws_val.append([
            v.user_input, v.ncbi_organism_name or "", v.taxonomy_id, v.accession or "",
            "MATCH" if v.is_match else "MISMATCH", v.mismatch_type or "", v.details, v.checked_at,
        ])
    _style_sheet(ws_val)
    if ws_val.max_row >= 2:
        ws_val.conditional_formatting.add(
            f"E2:E{ws_val.max_row}",
            CellIsRule(operator="equal", formula=['"MISMATCH"'],
                       fill=PatternFill("solid", fgColor="FFC7CE"), font=Font(color="9C0006", bold=True)),
        )
        ws_val.conditional_formatting.add(
            f"E2:E{ws_val.max_row}",
            CellIsRule(operator="equal", formula=['"MATCH"'],
                       fill=PatternFill("solid", fgColor="C6EFCE"), font=Font(color="006100", bold=True)),
        )

    # 5. Statistics Sheet + Family Detection BarChart
    ws_stat = wb.create_sheet("Statistics")
    ws_stat.append(["Metric", "Value"])
    stat_rows = [
        ("Total Organisms", metrics["total_organisms"]),
        ("Total Assemblies", metrics["total_assemblies"]),
        ("Downloaded Genomes", metrics["downloaded_genomes"]),
        ("Total Proteins Indexed", metrics["total_proteins"]),
        ("Unique WP_ Accessions", metrics["total_wp_accessions"]),
        ("Successful Analyses", metrics["successful_analyses"]),
        ("Failed Analyses", metrics["failed_analyses"]),
        ("Total Protein Matches", f"=COUNTA(Protein_Details!A2:A{max(2, ws_prot.max_row)})" if matches else 0),
        ("Total Validation Records", len(validations)),
        ("Validation Mismatches", sum(1 for v in validations if not v.is_match)),
        ("Logged Errors", len(errors)),
    ]
    for label, val in stat_rows:
        ws_stat.append([label, val])

    # Add a clean family summary breakdown table to power an openpyxl BarChart
    if families:
        ws_stat.cell(row=1, column=4, value="Protein_Family")
        ws_stat.cell(row=1, column=5, value="Total_Hits")
        ws_stat.cell(row=1, column=6, value="Confirmed_or_High")
        for idx, fam in enumerate(families, start=2):
            fam_hits = [m for m in matches if m.family_name == fam.name]
            conf_hits = sum(
                1 for m in fam_hits
                if m.confidence in (MatchConfidence.CONFIRMED, MatchConfidence.HIGH_CONFIDENCE)
            )
            ws_stat.cell(row=idx, column=4, value=fam.name)
            ws_stat.cell(row=idx, column=5, value=len(fam_hits))
            ws_stat.cell(row=idx, column=6, value=conf_hits)

        chart = BarChart()
        chart.type = "col"
        chart.style = 10
        chart.title = "Protein Family Detections"
        chart.y_axis.title = "Hits"
        chart.x_axis.title = "Protein Family"
        data_ref = Reference(ws_stat, min_col=5, max_col=6, min_row=1, max_row=1 + len(families))
        cats_ref = Reference(ws_stat, min_col=4, min_row=2, max_row=1 + len(families))
        chart.add_data(data_ref, titles_from_data=True)
        chart.set_categories(cats_ref)
        chart.width = 16
        chart.height = 9
        ws_stat.add_chart(chart, "D8")

    _style_sheet(ws_stat)

    # 6. Errors Sheet
    ws_err = wb.create_sheet("Errors")
    ws_err.append(["Timestamp", "Stage", "Entity", "Error_Type", "Message", "Details"])
    for e in errors:
        ws_err.append([
            e.get("created_at", ""), e.get("stage", ""), e.get("entity_ref", ""),
            e.get("error_type", ""), e.get("message", ""), e.get("details", ""),
        ])
    _style_sheet(ws_err)

    wb.save(output_path)
    return output_path
