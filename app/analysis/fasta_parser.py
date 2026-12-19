from __future__ import annotations

import gzip
import re
from pathlib import Path
from typing import Iterator, List, Optional, Tuple

from app.domain.models.entities import Protein

WP_REGEX = re.compile(r"\b(WP_\d+(?:\.\d+)?)\b")
GENE_REGEX = re.compile(r"\[gene=([^\]]+)\]", re.IGNORECASE)
LOCUS_REGEX = re.compile(r"\[locus_tag=([^\]]+)\]", re.IGNORECASE)
PROTEIN_TAG_REGEX = re.compile(r"\[protein=([^\]]+)\]", re.IGNORECASE)
ORG_BRACKET_REGEX = re.compile(r"\[([^\[\]=]+)\]\s*$")


def _open_fasta(path: Path):
    if str(path).lower().endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "r", encoding="utf-8", errors="replace")


def iter_fasta_records(fasta_path: Path) -> Iterator[Tuple[str, str, str]]:
    try:
        from Bio import SeqIO  # type: ignore
        with _open_fasta(fasta_path) as handle:
            for rec in SeqIO.parse(handle, "fasta"):
                yield str(rec.id), str(rec.description), str(rec.seq)
        return
    except ImportError:
        pass

    with _open_fasta(fasta_path) as handle:
        header: Optional[str] = None
        seq_parts: List[str] = []
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith(">"):
                if header is not None:
                    yield header.split()[0], header, "".join(seq_parts)
                header = line[1:].strip()
                seq_parts = []
            else:
                seq_parts.append(line)
        if header is not None:
            yield header.split()[0], header, "".join(seq_parts)


def extract_wp_accession(record_id: str, description: str) -> Optional[str]:
    m = WP_REGEX.search(record_id)
    if m:
        return m.group(1)
    m = WP_REGEX.search(description)
    if m:
        return m.group(1)
    return None


def parse_header_metadata(record_id: str, description: str) -> dict:
    rest = description[len(record_id):].strip() if description.startswith(record_id) else description.strip()
    gene_m = GENE_REGEX.search(rest)
    locus_m = LOCUS_REGEX.search(rest)
    prot_tag_m = PROTEIN_TAG_REGEX.search(rest)

    gene_name = gene_m.group(1).strip() if gene_m else None
    locus_tag = locus_m.group(1).strip() if locus_m else None

    if prot_tag_m:
        protein_name = prot_tag_m.group(1).strip()
    else:
        clean = ORG_BRACKET_REGEX.sub("", rest).strip()
        clean = re.sub(r"\[[^\]]+=[^\]]+\]", "", clean).strip()
        protein_name = clean or record_id

    return {
        "protein_name": protein_name,
        "description": rest,
        "gene_name": gene_name,
        "locus_tag": locus_tag,
        "wp_accession": extract_wp_accession(record_id, description),
    }


def parse_protein_fasta(
    fasta_path: Path, project_id: int, assembly_id: int,
    organism_name: str = "", assembly_accession: str = "", include_sequence: bool = False,
) -> List[Protein]:
    fasta_path = Path(fasta_path)
    if not fasta_path.exists():
        raise FileNotFoundError(f"Protein FASTA file not found: {fasta_path}")

    proteins: List[Protein] = []
    seen_accessions: set[str] = set()

    for rec_id, desc, seq in iter_fasta_records(fasta_path):
        clean_id = rec_id.split("|")[-1] if "|" in rec_id and not rec_id.startswith(("WP_", "NP_", "YP_", "XP_")) else rec_id
        wp = extract_wp_accession(rec_id, desc)
        primary_acc = wp if (wp and rec_id.startswith("ref|")) else clean_id
        if primary_acc in seen_accessions:
            continue
        seen_accessions.add(primary_acc)

        meta = parse_header_metadata(rec_id, desc)
        seq_clean = seq.replace("*", "").strip()
        proteins.append(
            Protein(
                project_id=project_id, assembly_id=assembly_id, protein_accession=primary_acc,
                wp_accession=meta["wp_accession"], protein_name=meta["protein_name"],
                description=meta["description"], gene_name=meta["gene_name"],
                locus_tag=meta["locus_tag"], length=len(seq_clean),
                is_hypothetical=("hypothetical" in (meta["protein_name"] or "").lower()),
                sequence_file=str(fasta_path), sequence=seq_clean if include_sequence else None,
                organism_name=organism_name, assembly_accession=assembly_accession,
            )
        )
    return proteins
