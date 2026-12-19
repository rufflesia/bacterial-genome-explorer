from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from app.domain.models.entities import MatchConfidence, MatchMethod, Protein, ProteinFamily, ProteinMatch
from app.infrastructure.tools.system_probe import subprocess_no_window_kwargs


@dataclass
class HmmHit:
    target_name: str
    query_name: str
    evalue: float
    score: float
    bias: float
    description: str = ""


def parse_hmmer_tblout(tblout_text: str) -> List[HmmHit]:
    hits: List[HmmHit] = []
    for line in tblout_text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 7:
            continue
        hits.append(
            HmmHit(
                target_name=parts[0], query_name=parts[2],
                evalue=float(parts[4]), score=float(parts[5]), bias=float(parts[6]),
                description=" ".join(parts[18:]) if len(parts) > 18 else "",
            )
        )
    return hits


class HmmerRunner:
    def __init__(self, hmmsearch_path: Optional[str], timeout: int = 300) -> None:
        self.hmmsearch_path = hmmsearch_path
        self.timeout = timeout

    def is_available(self) -> bool:
        return bool(self.hmmsearch_path and Path(self.hmmsearch_path).is_file())

    def run_hmmsearch(
        self, hmm_profile: Path, target_fasta: Path, family: ProteinFamily,
        proteins_by_acc: Dict[str, Protein], analysis_run_id: Optional[int] = None,
    ) -> List[ProteinMatch]:
        if not self.is_available():
            raise FileNotFoundError("Local HMMER executable (hmmsearch) is not installed.")
        with tempfile.TemporaryDirectory(prefix="bge_hmmer_") as tmpdir:
            tbl_path = Path(tmpdir) / "hits.tblout"
            res = subprocess.run(
                [str(self.hmmsearch_path), "--tblout", str(tbl_path), "-E", str(family.evalue_threshold),
                 str(hmm_profile), str(target_fasta)],
                capture_output=True, text=True, timeout=self.timeout, check=False, **subprocess_no_window_kwargs(),
            )
            if res.returncode != 0:
                raise RuntimeError(f"hmmsearch failed: {res.stderr.strip()}")
            tbl_text = tbl_path.read_text(encoding="utf-8", errors="replace") if tbl_path.exists() else ""
            return self.hits_to_matches(parse_hmmer_tblout(tbl_text), family, proteins_by_acc, analysis_run_id)

    def hits_to_matches(
        self, hits: List[HmmHit], family: ProteinFamily,
        proteins_by_acc: Dict[str, Protein], analysis_run_id: Optional[int] = None,
    ) -> List[ProteinMatch]:
        matches: List[ProteinMatch] = []
        seen: set[str] = set()
        for h in hits:
            if h.evalue > family.evalue_threshold or h.target_name in seen:
                continue
            seen.add(h.target_name)
            prot = proteins_by_acc.get(h.target_name)
            if not prot:
                continue
            conf = MatchConfidence.HIGH_CONFIDENCE if h.evalue <= 1e-10 else MatchConfidence.POSSIBLE
            matches.append(
                ProteinMatch(
                    project_id=prot.project_id, analysis_run_id=analysis_run_id,
                    assembly_id=prot.assembly_id, protein_id=prot.id, family_id=family.id or 0,
                    family_name=family.name, protein_name=prot.protein_name,
                    protein_accession=prot.protein_accession, wp_accession=prot.wp_accession,
                    gene_name=prot.gene_name, protein_length=prot.length, is_hypothetical=prot.is_hypothetical,
                    match_method=MatchMethod.HMMER, evalue=h.evalue, bit_score=h.score,
                    domain_hit=h.query_name, confidence=conf,
                    notes=f"HMMER domain '{h.query_name}' (score={h.score:.1f}, E={h.evalue:.2e})",
                )
            )
        return matches
