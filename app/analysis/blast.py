from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from app.domain.models.entities import MatchConfidence, MatchMethod, Protein, ProteinFamily, ProteinMatch
from app.infrastructure.tools.system_probe import subprocess_no_window_kwargs


@dataclass
class BlastHit:
    qseqid: str
    sseqid: str
    pident: float
    align_len: int
    qlen: int
    slen: int
    evalue: float
    bitscore: float

    @property
    def coverage(self) -> float:
        denom = min(self.qlen, self.slen) if (self.qlen and self.slen) else max(self.qlen, self.slen, 1)
        return round(min(100.0, (self.align_len / max(denom, 1)) * 100.0), 2)


def parse_blast_tabular(tsv_output: str) -> List[BlastHit]:
    hits: List[BlastHit] = []
    for line in tsv_output.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("	")
        if len(parts) < 8:
            continue
        hits.append(
            BlastHit(
                qseqid=parts[0], sseqid=parts[1], pident=float(parts[2]),
                align_len=int(parts[3]), qlen=int(parts[4]), slen=int(parts[5]),
                evalue=float(parts[6]), bitscore=float(parts[7]),
            )
        )
    return hits


class BlastpRunner:
    def __init__(self, blastp_path: Optional[str], makeblastdb_path: Optional[str], timeout: int = 300) -> None:
        self.blastp_path = blastp_path
        self.makeblastdb_path = makeblastdb_path
        self.timeout = timeout

    def is_available(self) -> bool:
        return bool(
            self.blastp_path and self.makeblastdb_path
            and Path(self.blastp_path).is_file() and Path(self.makeblastdb_path).is_file()
        )

    def run_blastp(
        self, query_fasta: Path, subject_fasta: Path, family: ProteinFamily,
        proteins_by_acc: Dict[str, Protein], analysis_run_id: Optional[int] = None,
    ) -> List[ProteinMatch]:
        if not self.is_available():
            raise FileNotFoundError("Local BLAST+ executables (blastp / makeblastdb) are not installed.")
        with tempfile.TemporaryDirectory(prefix="bge_blast_") as tmpdir:
            db_prefix = Path(tmpdir) / "protdb"
            mk = subprocess.run(
                [str(self.makeblastdb_path), "-in", str(subject_fasta), "-dbtype", "prot", "-out", str(db_prefix)],
                capture_output=True, text=True, timeout=self.timeout, check=False, **subprocess_no_window_kwargs(),
            )
            if mk.returncode != 0:
                raise RuntimeError(f"makeblastdb failed: {mk.stderr.strip()}")
            bp = subprocess.run(
                [
                    str(self.blastp_path), "-query", str(query_fasta), "-db", str(db_prefix),
                    "-evalue", str(family.evalue_threshold),
                    "-outfmt", "6 qseqid sseqid pident length qlen slen evalue bitscore",
                    "-max_target_seqs", "20",
                ],
                capture_output=True, text=True, timeout=self.timeout, check=False, **subprocess_no_window_kwargs(),
            )
            if bp.returncode != 0:
                raise RuntimeError(f"blastp failed: {bp.stderr.strip()}")
            return self.hits_to_matches(parse_blast_tabular(bp.stdout), family, proteins_by_acc, analysis_run_id)

    def hits_to_matches(
        self, hits: List[BlastHit], family: ProteinFamily,
        proteins_by_acc: Dict[str, Protein], analysis_run_id: Optional[int] = None,
    ) -> List[ProteinMatch]:
        best_per_subject: Dict[str, BlastHit] = {}
        for h in hits:
            if h.evalue > family.evalue_threshold:
                continue
            if h.pident < family.identity_threshold or h.coverage < family.coverage_threshold:
                continue
            prev = best_per_subject.get(h.sseqid)
            if prev is None or h.bitscore > prev.bitscore:
                best_per_subject[h.sseqid] = h

        matches: List[ProteinMatch] = []
        for sseqid, hit in best_per_subject.items():
            prot = proteins_by_acc.get(sseqid)
            if prot is None:
                for acc, p in proteins_by_acc.items():
                    if acc in sseqid or (p.wp_accession and p.wp_accession in sseqid):
                        prot = p
                        break
            if prot is None:
                continue
            if hit.pident >= 70.0 and hit.coverage >= 75.0 and hit.evalue <= 1e-20:
                conf = MatchConfidence.HIGH_CONFIDENCE
            elif hit.pident >= family.identity_threshold and hit.coverage >= family.coverage_threshold:
                conf = MatchConfidence.POSSIBLE
            else:
                conf = MatchConfidence.NO_MATCH
            matches.append(
                ProteinMatch(
                    project_id=prot.project_id, analysis_run_id=analysis_run_id,
                    assembly_id=prot.assembly_id, protein_id=prot.id, family_id=family.id or 0,
                    family_name=family.name, protein_name=prot.protein_name,
                    protein_accession=prot.protein_accession, wp_accession=prot.wp_accession,
                    gene_name=prot.gene_name, protein_length=prot.length, is_hypothetical=prot.is_hypothetical,
                    match_method=MatchMethod.BLASTP, identity=round(hit.pident, 2),
                    coverage=hit.coverage, evalue=hit.evalue, bit_score=hit.bitscore,
                    confidence=conf,
                    notes=f"BLASTp vs {hit.qseqid}: {hit.pident:.1f}% id, {hit.coverage:.1f}% cov, E={hit.evalue:.2e}",
                )
            )
        return matches
