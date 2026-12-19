from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Tuple

from app.domain.models.entities import MatchConfidence, MatchMethod, ProteinMatch


CONFIDENCE_RANK = {
    MatchConfidence.CONFIRMED: 6,
    MatchConfidence.HIGH_CONFIDENCE: 5,
    MatchConfidence.POSSIBLE: 4,
    MatchConfidence.ANNOTATION_ONLY: 3,
    MatchConfidence.NO_MATCH: 2,
    MatchConfidence.ANALYSIS_FAILED: 1,
}


def synthesize_evidence(raw_matches: List[ProteinMatch]) -> List[ProteinMatch]:
    grouped: Dict[Tuple[int, int, str], List[ProteinMatch]] = defaultdict(list)
    for m in raw_matches:
        grouped[(m.assembly_id, m.family_id, m.protein_accession)].append(m)

    synthesized: List[ProteinMatch] = []
    for _, group in grouped.items():
        if len(group) == 1:
            synthesized.append(group[0])
            continue

        blast = next((m for m in group if m.match_method == MatchMethod.BLASTP), None)
        hmmer = next((m for m in group if m.match_method == MatchMethod.HMMER), None)
        annot = next((m for m in group if m.match_method == MatchMethod.ANNOTATION), None)

        base = blast or hmmer or annot or group[0]
        if blast and hmmer:
            conf = MatchConfidence.CONFIRMED
            method = MatchMethod.COMBINED
            notes = f"Confirmed by BLASTp + HMMER ({hmmer.domain_hit or 'domain'})"
        elif blast and annot:
            conf = (
                MatchConfidence.CONFIRMED
                if blast.confidence == MatchConfidence.HIGH_CONFIDENCE
                else MatchConfidence.HIGH_CONFIDENCE
            )
            method = MatchMethod.COMBINED
            notes = f"Corroborated by BLASTp + Annotation ({blast.notes})"
        elif hmmer and annot:
            conf = MatchConfidence.HIGH_CONFIDENCE
            method = MatchMethod.COMBINED
            notes = f"Corroborated by HMMER ({hmmer.domain_hit}) + Annotation"
        else:
            best = max(group, key=lambda x: CONFIDENCE_RANK[x.confidence])
            conf = best.confidence
            method = best.match_method
            notes = best.notes

        synthesized.append(
            ProteinMatch(
                project_id=base.project_id, analysis_run_id=base.analysis_run_id,
                assembly_id=base.assembly_id, protein_id=base.protein_id, family_id=base.family_id,
                family_name=base.family_name, protein_name=base.protein_name,
                protein_accession=base.protein_accession, wp_accession=base.wp_accession,
                gene_name=base.gene_name, protein_length=base.protein_length, is_hypothetical=base.is_hypothetical,
                match_method=method,
                identity=blast.identity if blast else base.identity,
                coverage=blast.coverage if blast else base.coverage,
                evalue=(blast.evalue if blast else (hmmer.evalue if hmmer else base.evalue)),
                bit_score=(blast.bit_score if blast else (hmmer.bit_score if hmmer else base.bit_score)),
                domain_hit=hmmer.domain_hit if hmmer else base.domain_hit,
                confidence=conf, notes=notes,
            )
        )
    return synthesized


def best_confidence(confidences: List[MatchConfidence]) -> MatchConfidence:
    if not confidences:
        return MatchConfidence.NO_MATCH
    return max(confidences, key=lambda c: CONFIDENCE_RANK.get(c, 0))
