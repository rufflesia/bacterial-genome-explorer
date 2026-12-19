from __future__ import annotations

import csv
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import pandas as pd

from app.analysis.protein_dictionary import ProteinDictionary


GENOME_ACC_RE = re.compile(r"^(GC[AF]_\d+(?:\.\d+)?)$", re.IGNORECASE)
PROTEIN_ACC_RE = re.compile(r"^((?:WP|NP|YP|XP|AP)_\d+(?:\.\d+)?)$", re.IGNORECASE)
BIOPROJECT_RE = re.compile(r"^(PRJ[NED][A-Z]\d+)$", re.IGNORECASE)
BIOSAMPLE_RE = re.compile(r"^(SAM[NED][A-Z]?\d+)$", re.IGNORECASE)
TAXID_RE = re.compile(r"^\d{2,9}$")
BACT_GENE_RE = re.compile(r"^[a-z]{3}[A-Z0-9][A-Za-z0-9-]{0,3}$")


def detect_query_type(query: str, dictionary: Optional[ProteinDictionary] = None) -> str:
    q = query.strip()
    if not q:
        return "empty"
    if GENOME_ACC_RE.match(q):
        return "genome_accession"
    if PROTEIN_ACC_RE.match(q):
        return "protein_accession"
    if BIOPROJECT_RE.match(q):
        return "bioproject"
    if BIOSAMPLE_RE.match(q):
        return "biosample"
    if TAXID_RE.match(q):
        return "taxid"
    if dictionary and dictionary.is_known_protein(q):
        return "protein_name"
    if BACT_GENE_RE.match(q):
        return "protein_name"
    return "organism_name"


@dataclass
class MultiSearchEntry:
    line_number: int
    raw_line: str
    targets: List[str] = field(default_factory=list)
    proteins: List[str] = field(default_factory=list)
    error: Optional[str] = None


def _split_protein_tokens(text: str) -> List[str]:
    try:
        tokens = shlex.split(text)
    except ValueError:
        tokens = text.split()
    out: List[str] = []
    for tok in tokens:
        for sub in tok.split(","):
            s = sub.strip()
            if s and s not in out:
                out.append(s)
    return out


def parse_multisearch_input(raw_text: str) -> List[MultiSearchEntry]:
    """Parses multi-line queries including composite syntax:
      Streptococcus pneumoniae, GCF_000006885.1, protein: pspA spf2 "surface protein A"
      GCF_000005845.2
      PRJNA57779, protein: rpoB gyrA
    """
    entries: List[MultiSearchEntry] = []
    for line_no, raw_line in enumerate(raw_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        proteins: List[str] = []
        target_part = line

        prot_match = re.search(r"(?:^|,|\s)proteins?\s*:\s*(.+)$", line, re.IGNORECASE)
        if prot_match:
            proteins = _split_protein_tokens(prot_match.group(1).strip())
            target_part = line[:prot_match.start()].strip().rstrip(",")
        elif ":" in line:
            left, right = line.split(":", 1)
            if right.strip() and not GENOME_ACC_RE.match(left.strip()):
                target_part = left.strip().rstrip(",")
                proteins = _split_protein_tokens(right.strip())

        targets = [t.strip() for t in target_part.split(",") if t.strip()]
        if not targets and not proteins:
            entries.append(MultiSearchEntry(line_no, line, error="Empty query line."))
            continue
        entries.append(MultiSearchEntry(line_number=line_no, raw_line=line, targets=targets, proteins=proteins))
    return entries


def spreadsheet_to_multisearch_text(
    file_path: Path,
    organism_col: Optional[str] = None,
    accession_col: Optional[str] = None,
    protein_col: Optional[str] = None,
) -> Tuple[str, List[str]]:
    """Converts a CSV or Excel sheet into Multi-Search text format.
    Returns (formatted_text, detected_columns)."""
    file_path = Path(file_path)
    if file_path.suffix.lower() in (".xlsx", ".xls"):
        df = pd.read_excel(file_path, dtype=str).fillna("")
    else:
        df = pd.read_csv(file_path, dtype=str, encoding="utf-8-sig").fillna("")

    cols = list(df.columns)
    lower_map = {c.strip().lower(): c for c in cols}

    org_c = organism_col or lower_map.get("organism_name") or lower_map.get("organism") or lower_map.get("bacteria")
    acc_c = accession_col or lower_map.get("assembly_accession") or lower_map.get("accession") or lower_map.get("gcf") or lower_map.get("gca")
    prot_c = protein_col or lower_map.get("protein") or lower_map.get("proteins") or lower_map.get("gene")

    lines: List[str] = []
    for _, row in df.iterrows():
        parts: List[str] = []
        if org_c and str(row.get(org_c, "")).strip():
            parts.append(str(row[org_c]).strip())
        if acc_c and str(row.get(acc_c, "")).strip():
            parts.append(str(row[acc_c]).strip())
        prot_val = str(row.get(prot_c, "")).strip() if prot_c else ""
        if not parts and not prot_val:
            continue
        base = ", ".join(parts)
        if prot_val:
            prot_clean = " ".join(
                f'"{p.strip()}"' if " " in p.strip() else p.strip()
                for p in re.split(r"[;,]+", prot_val)
                if p.strip()
            )
            lines.append(f"{base}, protein: {prot_clean}" if base else f"protein: {prot_clean}")
        else:
            lines.append(base)
    return "\n".join(lines), cols


@dataclass
class DatasetsDSLCommand:
    action: str          # summary | download | annotation
    resource: str        # genome | gene
    selector: str        # taxon | accession | bioproject
    targets: List[str]
    assembly_source: Optional[str] = None
    assembly_level: Optional[str] = None
    reference_only: bool = False
    annotated_only: bool = False
    includes: List[str] = field(default_factory=list)
    limit: int = 25


DSL_KEYWORDS = [
    "datasets", "summary", "download", "annotation",
    "genome", "gene", "taxon", "accession", "bioproject",
    "--assembly-source", "RefSeq", "GenBank",
    "--assembly-level", "complete", "chromosome", "scaffold", "contig",
    "--reference", "--annotated",
    "--include", "genome", "protein", "cds", "rna", "gff3", "gbff", "seq-report", "all",
    "--limit",
]

VALID_INCLUDES = {"genome", "protein", "cds", "rna", "gff3", "gtf", "gbff", "seq-report", "all", "none"}
VALID_LEVELS = {"complete", "complete_genome", "chromosome", "scaffold", "contig"}


def parse_datasets_dsl(command_text: str) -> DatasetsDSLCommand:
    """Safely parses an NCBI Datasets CLI-style query without invoking any OS shell."""
    raw = command_text.strip()
    if not raw:
        raise ValueError("Empty Datasets query.")
    try:
        tokens = shlex.split(raw)
    except ValueError as exc:
        raise ValueError(f"Unclosed quote in command: {exc}") from exc

    if tokens and tokens[0].lower() == "datasets":
        tokens = tokens[1:]
    if len(tokens) < 3:
        raise ValueError(
            "Syntax: summary|download genome taxon|accession|bioproject <target> [flags]  OR  download gene accession <WP_ID>"
        )

    action = tokens[0].lower()
    if action not in ("summary", "download", "annotation"):
        raise ValueError(f"Unsupported action '{action}'. Use 'summary', 'download', or 'annotation'.")

    if action == "annotation":
        # annotation accession GCF_000006885.1
        if tokens[1].lower() == "accession":
            idx = 2
        else:
            idx = 1
        targets = [t.strip(",") for t in tokens[idx:] if not t.startswith("--")]
        if not targets:
            raise ValueError("Specify an assembly accession (e.g. annotation accession GCF_000006885.1).")
        return DatasetsDSLCommand(action="annotation", resource="genome", selector="accession", targets=targets)

    resource = tokens[1].lower()
    if resource not in ("genome", "gene"):
        raise ValueError(f"Unsupported resource '{resource}'. Use 'genome' or 'gene'.")

    selector = tokens[2].lower()
    if selector not in ("taxon", "accession", "bioproject"):
        raise ValueError(f"Unsupported selector '{selector}'. Use 'taxon', 'accession', or 'bioproject'.")

    targets: List[str] = []
    assembly_source: Optional[str] = None
    assembly_level: Optional[str] = None
    reference_only = False
    annotated_only = False
    includes: List[str] = []
    limit = 25

    i = 3
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--assembly-source":
            i += 1
            if i >= len(tokens):
                raise ValueError("--assembly-source requires 'RefSeq' or 'GenBank'.")
            val = tokens[i].lower()
            if val not in ("refseq", "genbank"):
                raise ValueError(f"Invalid --assembly-source '{tokens[i]}'. Use RefSeq or GenBank.")
            assembly_source = "RefSeq" if val == "refseq" else "GenBank"
        elif tok == "--assembly-level":
            i += 1
            if i >= len(tokens):
                raise ValueError("--assembly-level requires complete, chromosome, scaffold, or contig.")
            val = tokens[i].lower()
            if val not in VALID_LEVELS:
                raise ValueError(f"Invalid --assembly-level '{tokens[i]}'.")
            assembly_level = "complete_genome" if val == "complete" else val
        elif tok == "--reference":
            reference_only = True
        elif tok == "--annotated":
            annotated_only = True
        elif tok == "--include":
            i += 1
            if i >= len(tokens):
                raise ValueError("--include requires comma-separated types (e.g. genome,protein,gff3).")
            for inc in tokens[i].split(","):
                inc_clean = inc.strip().lower()
                if inc_clean not in VALID_INCLUDES:
                    raise ValueError(f"Invalid --include value '{inc_clean}'. Valid: {', '.join(sorted(VALID_INCLUDES))}")
                includes.append(inc_clean)
        elif tok == "--limit":
            i += 1
            if i >= len(tokens) or not tokens[i].isdigit():
                raise ValueError("--limit requires a positive integer.")
            limit = max(1, min(200, int(tokens[i])))
        elif tok.startswith("--"):
            raise ValueError(f"Unknown flag '{tok}'.")
        else:
            targets.extend([p.strip() for p in tok.split(",") if p.strip()])
        i += 1

    if not targets:
        raise ValueError(f"Missing target value after '{selector}'.")

    return DatasetsDSLCommand(
        action=action,
        resource=resource,
        selector=selector,
        targets=targets,
        assembly_source=assembly_source,
        assembly_level=assembly_level,
        reference_only=reference_only,
        annotated_only=annotated_only,
        includes=includes,
        limit=limit,
    )
