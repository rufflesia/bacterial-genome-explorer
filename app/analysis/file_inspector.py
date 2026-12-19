from __future__ import annotations

import gzip
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DNA_CHARS = set("ACGTNacgtnRYKMSWBDHVrykmswbdhv-*")
AA_EXTRA_CHARS = set("EFILPQZefilpqz")


@dataclass
class LocalFileValidation:
    valid: bool
    file_kind: str        # genomic_fasta | protein_fasta | gff3 | gbff | seq_report | unknown
    record_count: int = 0
    error: str = ""
    suggested_organism: str = ""


def _open_text_auto(path: Path):
    if str(path).lower().endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "r", encoding="utf-8", errors="replace")


def validate_local_bio_file(file_path: Path) -> LocalFileValidation:
    """Validates an existing local bioinformatics file before importing into Files -> Local."""
    p = Path(file_path)
    if not p.is_file():
        return LocalFileValidation(False, "unknown", error="File does not exist.")
    if p.stat().st_size == 0:
        return LocalFileValidation(False, "unknown", error="File is empty (0 bytes).")

    lower = p.name.lower()
    if lower.endswith(".jsonl") or lower.endswith(".json"):
        try:
            with _open_text_auto(p) as fh:
                first = fh.readline().strip()
                json.loads(first)
            return LocalFileValidation(True, "seq_report", record_count=1)
        except Exception as exc:
            return LocalFileValidation(False, "unknown", error=f"Invalid JSON/JSONL file: {exc}")

    if lower.endswith((".gff", ".gff3", ".gff.gz", ".gff3.gz")):
        count = 0
        with _open_text_auto(p) as fh:
            for i, line in enumerate(fh):
                if i > 2000:
                    break
                if line.startswith("##gff-version"):
                    count += 1
                elif line.strip() and not line.startswith("#") and len(line.split("\t")) >= 9:
                    count += 1
        if count == 0:
            return LocalFileValidation(False, "unknown", error="File does not contain valid 9-column GFF3 records.")
        return LocalFileValidation(True, "gff3", record_count=count)

    if lower.endswith((".gbff", ".gbk", ".gb", ".gbff.gz")):
        with _open_text_auto(p) as fh:
            head = fh.read(4096)
        if "LOCUS" in head:
            return LocalFileValidation(True, "gbff", record_count=head.count("LOCUS"))
        return LocalFileValidation(False, "unknown", error="File does not contain valid GenBank LOCUS header.")

    # FASTA check (.fasta, .fa, .fna, .faa, .txt)
    headers: List[str] = []
    seq_sample: List[str] = []
    with _open_text_auto(p) as fh:
        for i, raw in enumerate(fh):
            line = raw.strip()
            if not line:
                continue
            if line.startswith(">"):
                headers.append(line[1:].strip())
            elif headers and len(seq_sample) < 60:
                seq_sample.append(line)
            elif not headers:
                return LocalFileValidation(
                    False, "unknown", error="Invalid FASTA format: first non-empty line must start with '>'."
                )
            if i > 5000 and len(headers) >= 1:
                break

    if not headers or not seq_sample:
        return LocalFileValidation(False, "unknown", error="No valid FASTA sequence records found.")

    joined = "".join(seq_sample)
    has_aa_only = any(ch in AA_EXTRA_CHARS for ch in joined)
    if lower.endswith((".faa", ".faa.gz")) or has_aa_only:
        kind = "protein_fasta"
    else:
        kind = "genomic_fasta"

    org = ""
    m = re.search(r"\[([^\[\]=]+)\]\s*$", headers[0])
    if m:
        org = m.group(1).strip()

    return LocalFileValidation(True, kind, record_count=len(headers), suggested_organism=org)


def read_file_preview(
    file_path: Path,
    start_line: int = 0,
    max_lines: int = 300,
    max_bytes: int = 32768,
    max_line_chars: int = 2048,
) -> Tuple[str, bool, int]:
    """Safely reads a bounded slice of any genomic/JSONL file without ever loading
    multi-megabyte single lines into memory or freezing Qt."""
    p = Path(file_path)
    if not p.is_file():
        return f"File not found: {p}", False, 0

    lines: List[str] = []
    total_bytes = 0
    has_more = False
    line_idx = 0

    with _open_text_auto(p) as fh:
        while True:
            chunk = fh.readline(max_line_chars + 1)
            if not chunk:
                break
            truncated_line = False
            if len(chunk) > max_line_chars and not chunk.endswith("\n"):
                truncated_line = True
                while True:
                    rest = fh.readline(65536)
                    if not rest or rest.endswith("\n"):
                        break
            if line_idx < start_line:
                line_idx += 1
                continue
            if len(lines) >= max_lines or total_bytes >= max_bytes:
                has_more = True
                break
            if truncated_line:
                chunk = chunk[:max_line_chars] + " ... [line truncated for preview]\n"
            lines.append(chunk)
            total_bytes += len(chunk.encode("utf-8", errors="ignore"))
            line_idx += 1

    return "".join(lines), has_more, start_line + len(lines)


def parse_seq_report_jsonl(jsonl_path: Path) -> List[Dict[str, Any]]:
    p = Path(jsonl_path)
    if not p.is_file():
        return []
    rows: List[Dict[str, Any]] = []
    with _open_text_auto(p) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                rows.append({
                    "accession": obj.get("refseqAccession") or obj.get("genbankAccession") or "",
                    "chr_name": obj.get("chrName") or obj.get("assignedMolecule") or "",
                    "role": obj.get("role") or obj.get("assignedMoleculeLocationType") or "",
                    "length": obj.get("length", 0),
                    "gc_percent": obj.get("gcPercent", ""),
                    "assembly_unit": obj.get("assemblyUnit") or "",
                })
            except Exception:
                continue
    return rows


def parse_gff3_features(gff_path: Path, limit: int = 300) -> List[Dict[str, str]]:
    p = Path(gff_path)
    if not p.is_file():
        return []
    features: List[Dict[str, str]] = []
    with _open_text_auto(p) as fh:
        for line in fh:
            if not line or line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 9:
                continue
            ftype = parts[2]
            if ftype not in ("CDS", "gene", "rRNA", "tRNA"):
                continue
            attrs = dict(
                kv.split("=", 1) for kv in parts[8].split(";") if "=" in kv
            )
            features.append({
                "seqid": parts[0],
                "type": ftype,
                "start": parts[3],
                "end": parts[4],
                "strand": parts[6],
                "locus_tag": attrs.get("locus_tag", ""),
                "gene": attrs.get("gene", attrs.get("Name", "")),
                "product": attrs.get("product", ""),
                "protein_id": attrs.get("protein_id", ""),
            })
            if len(features) >= limit:
                break
    return features


def get_genomic_neighbors(
    gff_path: Path,
    protein_accession: Optional[str] = None,
    locus_tag: Optional[str] = None,
    window: int = 2,
) -> List[Dict[str, str]]:
    """Extracts ±window neighboring CDS features around a protein/locus_tag (operon context)."""
    p = Path(gff_path)
    if not p.is_file() or (not protein_accession and not locus_tag):
        return []
    cds_list: List[Dict[str, str]] = []
    target_idx: Optional[int] = None

    with _open_text_auto(p) as fh:
        for line in fh:
            if not line or line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 9 or parts[2] != "CDS":
                continue
            attrs = dict(kv.split("=", 1) for kv in parts[8].split(";") if "=" in kv)
            entry = {
                "seqid": parts[0],
                "start": parts[3],
                "end": parts[4],
                "strand": parts[6],
                "locus_tag": attrs.get("locus_tag", ""),
                "gene": attrs.get("gene", ""),
                "product": attrs.get("product", ""),
                "protein_id": attrs.get("protein_id", ""),
                "is_target": "NO",
            }
            if (protein_accession and entry["protein_id"] == protein_accession) or (
                locus_tag and entry["locus_tag"] == locus_tag
            ):
                target_idx = len(cds_list)
                entry["is_target"] = "YES"
            cds_list.append(entry)

    if target_idx is None:
        return []
    lo = max(0, target_idx - window)
    hi = min(len(cds_list), target_idx + window + 1)
    return cds_list[lo:hi]
