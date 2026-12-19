from __future__ import annotations

import unittest
from app.analysis.blast import BlastpRunner, parse_blast_tabular
from app.analysis.domain_analysis import synthesize_evidence
from app.analysis.hmm import HmmerRunner, parse_hmmer_tblout
from app.analysis.protein_search import search_proteins_by_annotation
from app.domain.models.entities import MatchConfidence, MatchMethod, Protein, ProteinFamily


class TestAnalysisEngines(unittest.TestCase):
    def setUp(self):
        self.proteins = [
            Protein(id=1, project_id=1, assembly_id=10, protein_accession="WP_000419283.1", wp_accession="WP_000419283.1",
                    protein_name="pneumococcal surface protein A", description="pneumococcal surface protein A [gene=pspA]",
                    gene_name="pspA", length=619),
            Protein(id=2, project_id=1, assembly_id=10, protein_accession="WP_000729412.1", wp_accession="WP_000729412.1",
                    protein_name="choline binding protein A", description="choline binding protein A [gene=cbpA]",
                    gene_name="cbpA", length=693),
        ]
        self.fam_pspa = ProteinFamily(id=1, project_id=1, name="PspA", synonyms=["pneumococcal surface protein A", "pspA"])
        self.fam_pspc = ProteinFamily(id=2, project_id=1, name="PspC", synonyms=["CbpA", "choline binding protein A"])

    def test_annotation_never_marked_confirmed(self):
        hits = search_proteins_by_annotation(self.proteins, self.fam_pspa)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].confidence, MatchConfidence.ANNOTATION_ONLY)
        self.assertEqual(hits[0].match_method, MatchMethod.ANNOTATION)

        syn_hits = search_proteins_by_annotation(self.proteins, self.fam_pspc)
        self.assertEqual(len(syn_hits), 1)
        self.assertEqual(syn_hits[0].wp_accession, "WP_000729412.1")
        self.assertEqual(syn_hits[0].confidence, MatchConfidence.ANNOTATION_ONLY)

    def test_blast_hmmer_parsing_and_synthesis_confirms_match(self):
        annot = search_proteins_by_annotation(self.proteins, self.fam_pspa)

        tsv = "ref_PspA\tWP_000419283.1\t88.5\t590\t600\t619\t1.2e-150\t840.2\n"
        blast_hits = parse_blast_tabular(tsv)
        blast_matches = BlastpRunner(None, None).hits_to_matches(
            blast_hits, self.fam_pspa, {p.protein_accession: p for p in self.proteins}
        )
        self.assertEqual(len(blast_matches), 1)
        self.assertEqual(blast_matches[0].confidence, MatchConfidence.HIGH_CONFIDENCE)

        tblout = "WP_000419283.1 - Choline_bind_1 PF01473 2.5e-42 145.3 1.2 3.0e-42 145.0 1.2 1 1 0 0 1 1 1 1 desc\n"
        hmm_hits = parse_hmmer_tblout(tblout)
        hmm_matches = HmmerRunner(None).hits_to_matches(
            hmm_hits, self.fam_pspa, {p.protein_accession: p for p in self.proteins}
        )
        self.assertEqual(len(hmm_matches), 1)
        self.assertEqual(hmm_matches[0].domain_hit, "Choline_bind_1")

        combined = synthesize_evidence(annot + blast_matches + hmm_matches)
        self.assertEqual(len(combined), 1)
        self.assertEqual(combined[0].confidence, MatchConfidence.CONFIRMED)
        self.assertEqual(combined[0].match_method, MatchMethod.COMBINED)
