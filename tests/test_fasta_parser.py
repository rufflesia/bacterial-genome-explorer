from __future__ import annotations

import gzip
import tempfile
import unittest
from pathlib import Path

from app.analysis.fasta_parser import extract_wp_accession, parse_protein_fasta


class TestFastaParser(unittest.TestCase):
    def test_parse_wp_and_non_wp_accessions(self):
        sample_faa = Path(__file__).resolve().parent.parent / "sample_data" / "GCF_000006885.1_proteins.faa"
        proteins = parse_protein_fasta(
            sample_faa, project_id=1, assembly_id=1,
            organism_name="Streptococcus pneumoniae", assembly_accession="GCF_000006885.1",
            include_sequence=False,
        )
        self.assertEqual(len(proteins), 5)
        wp_list = [p.wp_accession for p in proteins if p.wp_accession]
        self.assertEqual(len(wp_list), 4)
        self.assertIn("WP_000419283.1", wp_list)
        non_wp = [p for p in proteins if p.wp_accession is None]
        self.assertEqual(len(non_wp), 1)
        self.assertEqual(non_wp[0].protein_accession, "NP_344551.1")
        self.assertTrue(all(p.sequence is None for p in proteins))
        self.assertTrue(all(p.length > 50 for p in proteins))
        self.assertEqual(proteins[0].gene_name, "pspA")
        self.assertEqual(proteins[0].locus_tag, "SP_0117")

    def test_parse_gzipped_fasta_and_deduplication(self):
        with tempfile.TemporaryDirectory() as td:
            gz = Path(td) / "prot.faa.gz"
            content = (
                ">WP_001122334.1 hypothetical protein [gene=abcA] [E. coli]\n"
                "MKTLLLTLVVVTIVCLDLGYA\n"
                ">WP_001122334.1 duplicate entry [E. coli]\n"
                "MKTLLLTLVVVTIVCLDLGYA\n"
            )
            with gzip.open(gz, "wt", encoding="utf-8") as fh:
                fh.write(content)
            prots = parse_protein_fasta(gz, project_id=1, assembly_id=2)
            self.assertEqual(len(prots), 1)
            self.assertEqual(prots[0].wp_accession, "WP_001122334.1")
            self.assertEqual(prots[0].length, 21)

    def test_extract_wp_from_pipe_header(self):
        self.assertEqual(extract_wp_accession("ref|WP_012345678.1|", "desc"), "WP_012345678.1")
        self.assertIsNone(extract_wp_accession("NP_414542.1", "thr operon leader"))
